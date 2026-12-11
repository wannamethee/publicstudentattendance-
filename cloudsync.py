"""
cloudsync.py - the school PC (SQLite) is the main server; Supabase (Postgres) keeps a copy for the cloud server.

Normal days: the school PC answers everybody, fast, on its own SQLite file. Every minute or so (only when something
changed) the changed tables are copied to Supabase. If the PC stops (power, sleep, crash) the cloud server takes
over on that copy (failover.py). When the PC is back it first MERGES what was typed on the cloud meanwhile into
its own file, then answers again.

Merge (three-way, row by row, on the primary key):
  base   = the rows as they were at the last successful copy (sync_base.db, written by push)
  local  = the rows in the school PC's file now
  cloud  = the rows in Supabase now
  a row changed on one side only             -> that change is kept (a cloud change is written into the PC's file)
  both sides made the same change            -> nothing to do
  both sides changed the same row differently -> a CONFLICT:
      teacher tables (scores, attendance, leaves ...)   the newer row wins (updated_at / submitted_at / created_at,
                                                        the cloud's row when they are equal or have no time)
      admin tables (settings, teachers, timetables ...) the admin chooses (sync_conflicts.json, /api/v1/sync/...);
                                                        until then the cloud keeps serving
      the row that loses is saved in backups/conflicts/ - nothing is ever overwritten without a copy
New rows get new ids: when the cloud takes over, its id counters jump by ID_JUMP (bump_cloud_sequences), so ids made
on the cloud never collide with ids made on the PC.

Only when SGS_CLOUD_URL is set and the PC's data is still SQLite (SGS_DATABASE_URL not set). Everything else is a no-op.

Command line (school PC folder):
    python cloudsync.py status | push [--force] | plan | force-local | force-cloud
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(os.environ.get("SGS_CLOUDSYNC_ROOT") or Path(__file__).resolve().parent)

CHECK_S = float(os.environ.get("SGS_SYNC_CHECK_S", "30"))        # how often the PC looks whether its file changed
MIN_GAP_S = float(os.environ.get("SGS_SYNC_MIN_GAP_S", "45"))    # at most one copy per this many seconds
FORCE_S = float(os.environ.get("SGS_SYNC_FORCE_S", "900"))       # a copy at least this often (also keeps Supabase awake)
ID_JUMP = 1_000_000

# who owns a table: the admin decides a conflict there. Everything else is teacher data: the newer row wins.
ADMIN_TABLES = {
    "app_settings", "class_advisors", "class_rooms", "class_students", "course_catalog", "course_sections", "courses",
    "daily_attendance_config", "exam_course_times", "exam_timetables", "exam_windows", "programs", "school_signatories",
    "school_teachers", "semester_configs", "student_dmc_info", "students", "system_admins", "teacher_timetables",
    "retired_courses", "retired_grades_history", "daily_attendance_future_removed",
}
OWN_TS = ("updated_at", "submitted_at", "created_at")

_lock = threading.RLock()
_state: Dict[str, Any] = {"last_push": None, "last_result": {}, "last_error": "", "db_stamp": None}
_plan_cache: Dict[str, Any] = {"at": 0.0, "plan": None}
_stop = threading.Event()
_thread: Optional[threading.Thread] = None
ACTIVE_CHECK = None            # failover.serving: only the active server copies its file to Supabase


class Pending(Exception):
    """The merge cannot finish: admin conflicts wait for a choice (or there is no base to merge against)."""


def _log(level: str, msg: str) -> None:
    print(f"[{level}] cloudsync: {msg}", flush=True)


def db_file() -> Path:
    return ROOT / "school_archive.db"


def base_file() -> Path:
    return ROOT / "sync_base.db"


def conflicts_file() -> Path:
    return ROOT / "sync_conflicts.json"


def cloud_url() -> str:
    return os.environ.get("SGS_CLOUD_URL", "").strip()


def enabled() -> bool:
    """The school PC runs on SQLite and has a cloud copy to feed."""
    return bool(cloud_url()) and not os.environ.get("SGS_DATABASE_URL", "").strip() and os.environ.get("SGS_CLOUDSYNC", "1") != "0"


def _mig():
    d = str(Path(__file__).resolve().parent / "deploy")
    if d not in sys.path:
        sys.path.insert(0, d)
    import migrate_sqlite_to_postgres as m
    return m


def _connect_pg(url: Optional[str] = None):
    """Own connection code: the cloud server's image has no deploy/ folder (the migration script lives there)."""
    import psycopg
    url = url or cloud_url() or os.environ.get("SGS_DATABASE_URL", "")
    kwargs = {"connect_timeout": 20, "application_name": "sgs_cloudsync"}
    if "sslmode=" not in url:
        kwargs["sslmode"] = "require"
    return psycopg.connect(url, **kwargs)


def _sqlite_ro() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{db_file().as_posix()}?mode=ro", uri=True, timeout=30)
    return con


# ----------------------------------------------------------------------------- rows and hashes
def _row_hash(mig, row) -> str:
    return hashlib.sha256("\x1f".join(mig.canon(v) for v in row).encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _read_rows(mig, plan: dict, rows) -> Tuple[Dict[str, str], Dict[str, tuple]]:
    """key -> hash, key -> row (values converted the same way on both sides)."""
    names = plan["names"]
    pk_idx = [names.index(c) for c in plan["pk"]]
    hashes: Dict[str, str] = {}
    full: Dict[str, tuple] = {}
    for row in rows:
        h = _row_hash(mig, row)
        key = "\x1f".join(mig.canon(row[i]) for i in pk_idx) if pk_idx else h
        hashes[key] = h
        full[key] = row
    return hashes, full


def _sqlite_table(mig, src: sqlite3.Connection, plan: dict):
    return _read_rows(mig, plan, mig.source_rows(src, plan))


def _pg_table(mig, cur, plan: dict):
    cols_sql = ", ".join(mig.qi(n) for n in plan["names"])
    cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = %s", (plan["table"],))
    if not cur.fetchone():
        return None
    cur.execute(f"SELECT {cols_sql} FROM public.{mig.qi(plan['table'])}")
    convs = plan["convs"]
    return _read_rows(mig, plan, (tuple(f(v) for f, v in zip(convs, row)) for row in cur.fetchall()))


# ----------------------------------------------------------------------------- the base (rows at the last copy)
def _base_conn() -> sqlite3.Connection:
    con = sqlite3.connect(base_file())
    con.execute("CREATE TABLE IF NOT EXISTS base (tbl TEXT NOT NULL, k TEXT NOT NULL, h TEXT NOT NULL, PRIMARY KEY (tbl, k))")
    con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    return con


def load_base() -> Optional[Dict[str, Dict[str, str]]]:
    """table -> key -> hash, or None when no copy has ever completed (then there is nothing to merge against)."""
    if not base_file().exists():
        return None
    con = _base_conn()
    try:
        if not con.execute("SELECT value FROM meta WHERE key = 'complete'").fetchone():
            return None
        out: Dict[str, Dict[str, str]] = {}
        for t, k, h in con.execute("SELECT tbl, k, h FROM base"):
            out.setdefault(t, {})[k] = h
        for (t,) in con.execute("SELECT value FROM meta WHERE key LIKE 'table:%'"):
            out.setdefault(t, {})
        return out
    finally:
        con.close()


def save_base(tables: Dict[str, Dict[str, str]], *, complete: bool = True) -> None:
    con = _base_conn()
    try:
        with con:
            for t, rows in tables.items():
                con.execute("DELETE FROM base WHERE tbl = ?", (t,))
                con.executemany("INSERT INTO base (tbl, k, h) VALUES (?, ?, ?)", [(t, k, h) for k, h in rows.items()])
                con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (f"table:{t}", t))
            if complete:
                con.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('complete', ?)", (datetime.now().isoformat(timespec="seconds"),))
    finally:
        con.close()


# ----------------------------------------------------------------------------- school PC -> Supabase
def _control_active(cur) -> Optional[str]:
    cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'server_control'")
    if not cur.fetchone():
        return None
    cur.execute("SELECT active FROM server_control WHERE id = 1 FOR SHARE")
    r = cur.fetchone()
    return r[0] if r else None


def _schema_ok(cur, plan: dict) -> bool:
    cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s",
                (plan["table"],))
    got = {n: d for n, d in cur.fetchall()}
    return bool(got) and all(got.get(n) == k for n, k in zip(plan["names"], plan["kinds"]))


def push(*, force: bool = False, expect_active: Tuple[str, ...] = ("school",)) -> Dict[str, Any]:
    """Copy the tables that changed since the last copy to Supabase (in one transaction, checked by SHA-256)."""
    res: Dict[str, Any] = {"tables": [], "rows": 0, "skipped": "", "error": ""}
    if not (cloud_url() or os.environ.get("SGS_DATABASE_URL")):
        return {**res, "skipped": "no cloud url"}
    with _lock:
        mig = _mig()
        src = _sqlite_ro()
        try:
            src.execute("BEGIN")
            plans = mig.analyse(src)
            base = load_base() or {}
            snaps: Dict[str, Dict[str, str]] = {}
            changed = []
            for p in plans:
                hashes, _ = _sqlite_table(mig, src, p)
                snaps[p["table"]] = hashes
                if force or p["table"] not in base or base[p["table"]] != hashes:
                    changed.append(p)
            if not changed:
                _state.update(last_push=time.time(), last_result={"changed": 0}, last_error="")
                return {**res, "skipped": "nothing changed"}
            with _connect_pg() as pg:
                cur = pg.cursor()
                active = _control_active(cur)
                if active is not None and active not in expect_active and not force:
                    pg.rollback()
                    return {**res, "skipped": f"the active server is '{active}', not this one"}
                for p in changed:
                    t = p["table"]
                    cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = %s", (t,))
                    exists = bool(cur.fetchone())
                    if exists and _schema_ok(cur, p):
                        cur.execute(f"TRUNCATE public.{mig.qi(t)}")
                    else:
                        if exists:
                            cur.execute(f"DROP TABLE public.{mig.qi(t)} CASCADE")
                        cur.execute(p["ddl"])
                    cols_sql = ", ".join(mig.qi(n) for n in p["names"])
                    with cur.copy(f"COPY public.{mig.qi(t)} ({cols_sql}) FROM STDIN") as cp:
                        for row in mig.source_rows(src, p):
                            cp.write_row(row)
                    if p["identity"]:
                        cur.execute("SELECT setval(pg_get_serial_sequence(%s, %s), "
                                    f"COALESCE(MAX({mig.qi(p['identity'])}), 1), MAX({mig.qi(p['identity'])}) IS NOT NULL) "
                                    f"FROM public.{mig.qi(t)}", (f"public.{mig.qi(t)}", p["identity"]))
                bad = []
                for p in changed:
                    got = _pg_table(mig, cur, p)
                    if got is None or got[0] != snaps[p["table"]]:
                        bad.append(p["table"])
                if bad:
                    pg.rollback()
                    raise RuntimeError("the copy does not match its source: " + ", ".join(bad) + " (rolled back)")
                pg.commit()
            save_base({p["table"]: snaps[p["table"]] for p in changed}, complete=True)
            if not base:
                # a first full copy: tables that did not change still count as copied
                save_base({t: h for t, h in snaps.items() if t not in {p["table"] for p in changed}}, complete=True)
            res["tables"] = [p["table"] for p in changed]
            res["rows"] = sum(len(snaps[p["table"]]) for p in changed)
            _state.update(last_push=time.time(), last_result={"changed": len(changed), "rows": res["rows"]}, last_error="")
            return res
        except Exception as e:
            res["error"] = f"{type(e).__name__}: {e}"[:300]
            _state["last_error"] = res["error"]
            _log("WARN", f"copy to Supabase failed, will retry: {res['error']}")
            return res
        finally:
            try:
                src.rollback()
            except Exception:
                pass
            src.close()


# ----------------------------------------------------------------------------- merge
def _display(plan: dict, row: Optional[tuple]) -> Optional[dict]:
    if row is None:
        return None
    out = {}
    for n, v in zip(plan["names"], row):
        if isinstance(v, (bytes, bytearray, memoryview)):
            v = f"<{len(bytes(v))} bytes>"
        elif isinstance(v, str) and len(v) > 300:
            v = v[:300] + "..."
        out[n] = v
    return out


def _ts(plan: dict, row: Optional[tuple]) -> str:
    if row is None:
        return ""
    for c in OWN_TS:
        if c in plan["names"]:
            v = row[plan["names"].index(c)]
            if isinstance(v, str) and v.strip():
                return v.strip()
    return ""


def _teacher_choice(plan: dict, lrow, crow) -> str:
    if lrow is None:
        return "cloud"            # deleted here, edited there: keep the data
    if crow is None:
        return "local"
    lt, ct = _ts(plan, lrow), _ts(plan, crow)
    return "local" if (lt and ct and lt > ct) else "cloud"


def _unique_indexes(src: sqlite3.Connection, table: str) -> List[List[str]]:
    out = []
    for idx in src.execute(f'PRAGMA index_list("{table}")').fetchall():
        if idx[2] and idx[3] in ("u", "c"):
            cols = [r[2] for r in src.execute(f'PRAGMA index_info("{idx[1]}")').fetchall()]
            if cols and all(cols):
                out.append(cols)
    return out


def plan_merge(src: sqlite3.Connection, pg_cur, base: Dict[str, Dict[str, str]], choices: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What to write into the PC's file, what auto-resolved, what waits for the admin. Reads only."""
    mig = _mig()
    choices = choices or {}
    plans = mig.analyse(src)
    out: Dict[str, Any] = {"apply": {}, "auto": [], "pending": [], "plans": {p["table"]: p for p in plans}, "ready": True,
                           "cloud_changes": 0, "local_changes": 0}
    for p in plans:
        t = p["table"]
        lh, lfull = _sqlite_table(mig, src, p)
        got = _pg_table(mig, pg_cur, p)
        if got is None:
            continue                       # the cloud has no such table: nothing from there
        ch, cfull = got
        b = base.get(t, {})
        ops: List[tuple] = []
        for key in set(lh) | set(ch) | set(b):
            bh, l, c = b.get(key), lh.get(key), ch.get(key)
            if l == c:
                continue
            if l == bh:                                    # only the cloud changed it
                ops.append((key, cfull.get(key)))
                out["cloud_changes"] += 1
            elif c == bh:                                  # only the PC changed it (copied up by the next push)
                out["local_changes"] += 1
            else:                                          # both, differently
                lrow, crow = lfull.get(key), cfull.get(key)
                cid = hashlib.sha1((t + "\x1f" + key).encode("utf-8", "surrogatepass")).hexdigest()[:16]
                item = {"id": cid, "table": t, "local": _display(p, lrow), "cloud": _display(p, crow),
                        "local_state": "deleted" if lrow is None else "changed", "cloud_state": "deleted" if crow is None else "changed"}
                if t in ADMIN_TABLES and cid not in choices:
                    out["pending"].append(item)
                    out["ready"] = False
                    continue
                choice = choices.get(cid) if t in ADMIN_TABLES else _teacher_choice(p, lrow, crow)
                item["winner"] = choice
                item["by"] = "admin" if t in ADMIN_TABLES else "newer row"
                out["auto"].append(item)
                if choice == "cloud":
                    ops.append((key, crow))
        # a row from the cloud whose natural key (a UNIQUE index) is already used by ANOTHER local row: made on both
        # sides with different ids. Without this check INSERT OR REPLACE would delete the local row silently.
        uniques = _unique_indexes(src, t) if ops else []
        if uniques:
            deleted_keys = {k for k, r in ops if r is None}
            replaced = {k for k, _ in ops}
            names = p["names"]
            for ucols in uniques:
                uidx = [names.index(c) for c in ucols]
                local_by_u = {}
                for lk, lr in lfull.items():
                    vt = tuple(lr[i] for i in uidx)
                    if None not in vt:
                        local_by_u[vt] = lk
                for key, row in list(ops):
                    if row is None:
                        continue
                    vt = tuple(row[i] for i in uidx)
                    other = local_by_u.get(vt)
                    if other is None or other == key or other in deleted_keys or other in replaced:
                        continue
                    lrow = lfull[other]
                    cid = hashlib.sha1((t + "u" + other + "" + key).encode("utf-8", "surrogatepass")).hexdigest()[:16]
                    item = {"id": cid, "table": t, "local": _display(p, lrow), "cloud": _display(p, row),
                            "local_state": "same natural key", "cloud_state": "same natural key"}
                    if t in ADMIN_TABLES and cid not in choices:
                        out["pending"].append(item)
                        out["ready"] = False
                        ops.remove((key, row))
                        continue
                    choice = choices.get(cid) if t in ADMIN_TABLES else _teacher_choice(p, lrow, row)
                    item["winner"] = choice
                    item["by"] = "admin" if t in ADMIN_TABLES else "newer row"
                    out["auto"].append(item)
                    if choice == "local":
                        ops.remove((key, row))              # the cloud's row is dropped; the next push removes it there too
                    else:
                        ops.insert(0, (other, None))        # the local row makes room for the cloud's
                        local_by_u.pop(vt, None)
        if ops:
            out["apply"][t] = {"ops": ops, "local_rows": lfull}
    return out


def _apply_local(plan_out: Dict[str, Any], dst: sqlite3.Connection) -> int:
    n = 0
    for t, info in plan_out["apply"].items():
        p = plan_out["plans"][t]
        names = p["names"]
        cols_sql = ", ".join('"' + c.replace('"', '""') + '"' for c in names)
        marks = ", ".join("?" for _ in names)
        pk_idx = [names.index(c) for c in p["pk"]]
        for key, row in info["ops"]:
            lrow = info["local_rows"].get(key)
            if row is None:
                if lrow is None:
                    continue
                where_cols = [names[i] for i in pk_idx] if pk_idx else names
                where_vals = [lrow[i] for i in pk_idx] if pk_idx else list(lrow)
                cond = " AND ".join(('"' + c.replace('"', '""') + '" IS ?') for c in where_cols)
                dst.execute(f'DELETE FROM "{t}" WHERE {cond}', where_vals)
            elif pk_idx:
                dst.execute(f'INSERT OR REPLACE INTO "{t}" ({cols_sql}) VALUES ({marks})', list(row))
            else:
                cond = " AND ".join(('"' + c.replace('"', '""') + '" IS ?') for c in names)
                if not dst.execute(f'SELECT 1 FROM "{t}" WHERE {cond}', list(row)).fetchone():
                    dst.execute(f'INSERT INTO "{t}" ({cols_sql}) VALUES ({marks})', list(row))
            n += 1
    return n


def clear_conflicts() -> None:
    _write_conflicts(None)


def _write_conflict_file(plan_out: Dict[str, Any], choices: Dict[str, str]) -> None:
    """Open conflicts AND the ones the admin already decided stay in the file until the merge is done (the choices
    are in it: dropping them would ask the admin again)."""
    items = plan_out["pending"] + [i for i in plan_out["auto"] if i.get("by") == "admin"]
    if not items:
        clear_conflicts()
        return
    ids = {i["id"] for i in items}
    _write_conflicts({"created": datetime.now().isoformat(timespec="seconds"), "items": items,
                      "choices": {k: v for k, v in choices.items() if k in ids}})


def _store_url() -> str:
    return cloud_url() or os.environ.get("SGS_DATABASE_URL", "").strip()


def _store_pg_read() -> Optional[Dict[str, Any]]:
    """The conflicts as the cloud holds them (both servers read and write there, so the admin can decide from either)."""
    if not _store_url():
        return None
    try:
        with _connect_pg(_store_url()) as pg:
            cur = pg.cursor()
            cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'sync_conflicts'")
            if not cur.fetchone():
                return {"items": [], "choices": {}}
            cur.execute("SELECT payload FROM sync_conflicts WHERE id = 1")
            r = cur.fetchone()
            pg.rollback()
            return json.loads(r[0]) if r else {"items": [], "choices": {}}
    except Exception:
        return None


def _store_pg_write(data: Optional[Dict[str, Any]]) -> None:
    if not _store_url():
        return
    try:
        with _connect_pg(_store_url()) as pg:
            cur = pg.cursor()
            cur.execute("CREATE TABLE IF NOT EXISTS sync_conflicts (id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL, "
                        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            cur.execute("ALTER TABLE sync_conflicts ENABLE ROW LEVEL SECURITY")
            if data is None:
                cur.execute("DELETE FROM sync_conflicts WHERE id = 1")
            else:
                cur.execute("INSERT INTO sync_conflicts (id, payload) VALUES (1, %s) ON CONFLICT (id) DO UPDATE SET "
                            "payload = EXCLUDED.payload, updated_at = now()", (json.dumps(data, ensure_ascii=False),))
            pg.commit()
    except Exception as e:
        _log("WARN", f"could not write the conflict list to the cloud: {e}")


def read_conflicts() -> Dict[str, Any]:
    """From the cloud table when it can be reached (the admin may have chosen on the cloud server), else the local file."""
    remote = _store_pg_read()
    if remote is not None:
        return remote
    try:
        return json.loads(conflicts_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": [], "choices": {}}


def _write_conflicts(data: Optional[Dict[str, Any]]) -> None:
    if data is None:
        try:
            conflicts_file().unlink()
        except OSError:
            pass
    else:
        try:
            conflicts_file().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass                       # the cloud server has no school folder to keep it in
    _store_pg_write(data)


def resolve(choices: Dict[str, str], everything: Optional[str] = None) -> Dict[str, Any]:
    """The admin's choice per conflict id ('local' = this PC's row, 'cloud' = the cloud's), or one choice for all."""
    data = read_conflicts()
    ids = [i["id"] for i in data.get("items", [])]
    new = dict(data.get("choices", {}))
    for k, v in (choices or {}).items():
        if k in ids and v in ("local", "cloud"):
            new[k] = v
    if everything in ("local", "cloud"):
        new = {i: everything for i in ids}
    data["choices"] = new
    _write_conflicts(data)
    _plan_cache["at"] = 0.0
    return {"open": len([i for i in ids if i not in new]), "chosen": len(new)}


def takeover_plan(force_refresh: bool = False) -> Dict[str, Any]:
    """Can this PC take over again? Reads the cloud (at most once a minute) and publishes the conflicts."""
    with _lock:
        if not force_refresh and _plan_cache["plan"] is not None and time.time() - _plan_cache["at"] < 60:
            return _plan_cache["plan"]
        base = load_base()
        if base is None:
            r = {"ready": False, "pending": 0, "reason": "no_base", "auto": 0, "cloud_changes": 0}
        else:
            src = _sqlite_ro()
            try:
                src.execute("BEGIN")
                with _connect_pg() as pg:
                    cur = pg.cursor()
                    choices = read_conflicts().get("choices", {})
                    po = plan_merge(src, cur, base, choices)
                    pg.rollback()
            finally:
                src.close()
            _write_conflict_file(po, choices)
            r = {"ready": po["ready"], "pending": len(po["pending"]), "reason": "" if po["ready"] else "conflicts",
                 "auto": len(po["auto"]), "cloud_changes": po["cloud_changes"], "local_changes": po["local_changes"]}
        _plan_cache.update(at=time.time(), plan=r)
        return r


def apply_takeover() -> Dict[str, Any]:
    """Run while both servers are paused: backup, merge the cloud's changes into the PC's file, push the result."""
    with _lock:
        base = load_base()
        if base is None:
            raise Pending("no copy was ever completed: run `python cloudsync.py force-local` (this PC's data wins) "
                          "or `force-cloud` (the cloud's data wins)")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        back = ROOT / "backups" / "before_takeover"
        back.mkdir(parents=True, exist_ok=True)
        s = sqlite3.connect(db_file()); d = sqlite3.connect(back / f"school_archive_{stamp}.db")
        try:
            s.backup(d)
        finally:
            d.close(); s.close()
        src = _sqlite_ro()
        try:
            src.execute("BEGIN")
            with _connect_pg() as pg:
                cur = pg.cursor()
                choices = read_conflicts().get("choices", {})
                po = plan_merge(src, cur, base, choices)
                pg.rollback()
        finally:
            src.close()
        _write_conflict_file(po, choices)
        if not po["ready"]:
            raise Pending(f"{len(po['pending'])} conflict(s) wait for the admin")
        if po["auto"]:
            loser_dir = ROOT / "backups" / "conflicts"
            loser_dir.mkdir(parents=True, exist_ok=True)
            (loser_dir / f"conflicts_{stamp}.json").write_text(json.dumps(po["auto"], ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        dst = sqlite3.connect(db_file(), timeout=60, isolation_level=None)
        try:
            dst.execute("BEGIN IMMEDIATE")
            n = _apply_local(po, dst)
            dst.execute("COMMIT")
        except Exception:
            try:
                dst.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            dst.close()
        r = push(expect_active=("", "school", "cloud"))
        if r.get("error"):
            raise RuntimeError("merged, but copying the result to Supabase failed: " + r["error"])
        _plan_cache["plan"] = None
        clear_conflicts()
        _log("INFO", f"takeover merge: {n} row(s) written from the cloud, {len(po['auto'])} conflict(s) resolved, "
                     f"{po['local_changes']} local change(s) copied up")
        return {"written": n, "auto": len(po["auto"]), "local_changes": po["local_changes"], "pushed": r.get("tables", [])}


# ----------------------------------------------------------------------------- the cloud side
def bump_cloud_sequences(url: Optional[str] = None) -> int:
    """The cloud takes over: its id counters jump, so rows made there never share an id with rows made on the PC."""
    n = 0
    with _connect_pg(url) as pg:
        cur = pg.cursor()
        cur.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' AND is_identity = 'YES'")
        for t, c in cur.fetchall():
            q = '"' + t.replace('"', '""') + '"'
            qc = '"' + c.replace('"', '""') + '"'
            cur.execute(f"SELECT setval(pg_get_serial_sequence('public.{q}', %s), COALESCE(MAX({qc}), 0) + %s, true) FROM public.{q}", (c, ID_JUMP))
            n += 1
        pg.commit()
    return n


# ----------------------------------------------------------------------------- background copy
def _db_stamp() -> Tuple:
    out = []
    for suffix in ("", "-wal"):
        try:
            st = os.stat(str(db_file()) + suffix)
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def tick() -> Optional[Dict[str, Any]]:
    """One look: copy when the file changed (or FORCE_S passed) and this server is the active one."""
    if not enabled():
        return None
    if ACTIVE_CHECK is not None and not ACTIVE_CHECK():
        return None
    now = time.time()
    last = _state["last_push"] or 0
    stamp = _db_stamp()
    changed = stamp != _state["db_stamp"]
    failed = bool(_state["last_error"])
    if not (changed or failed or now - last > FORCE_S) or now - last < MIN_GAP_S:
        return None
    r = push()
    if not r.get("error"):
        _state["db_stamp"] = stamp
    return r


def _loop() -> None:
    while not _stop.wait(CHECK_S):
        try:
            r = tick()
            if r and r.get("tables"):
                _log("INFO", f"copied to Supabase: {', '.join(r['tables'][:6])}{'...' if len(r['tables']) > 6 else ''} ({r['rows']} rows)")
        except Exception as e:
            _log("WARN", f"background copy: {e}")


def start_background() -> None:
    global _thread
    if not enabled() or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="cloudsync", daemon=True)
    _thread.start()


def stop_background(final_push: bool = True) -> None:
    _stop.set()
    if final_push and enabled() and (ACTIVE_CHECK is None or ACTIVE_CHECK()):
        try:
            push()
        except Exception as e:
            _log("WARN", f"final copy failed: {e}")


def status() -> Dict[str, Any]:
    c = read_conflicts()
    return {"enabled": enabled(), "last_push": _state["last_push"], "last_result": _state["last_result"],
            "last_error": _state["last_error"], "has_base": load_base() is not None,
            "conflicts_open": len([i for i in c.get("items", []) if i["id"] not in c.get("choices", {})]),
            "conflicts_total": len(c.get("items", []))}


def main(argv: List[str]) -> int:
    import cloud_config
    cloud_config.load()
    cmd = argv[0] if argv else "status"
    if cmd in ("push", "force-local", "plan", "force-cloud") and not (cloud_url() or os.environ.get("SGS_DATABASE_URL")):
        print("set SGS_CLOUD_URL first")
        return 2
    if cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=1, default=str))
    elif cmd == "push":
        print(push(force="--force" in argv))
    elif cmd == "force-local":
        print(push(force=True, expect_active=("", "school", "cloud")))
    elif cmd == "plan":
        print(takeover_plan(force_refresh=True))
    elif cmd == "force-cloud":
        mig = _mig()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        (ROOT / "backups").mkdir(exist_ok=True)
        s = sqlite3.connect(db_file()); d = sqlite3.connect(ROOT / "backups" / f"before_force_cloud_{stamp}.db")
        s.backup(d); d.close(); s.close()
        src = _sqlite_ro(); plans = mig.analyse(src); src.close()
        dst = sqlite3.connect(db_file(), timeout=60, isolation_level=None)
        snaps = {}
        with _connect_pg() as pg:
            cur = pg.cursor()
            dst.execute("BEGIN IMMEDIATE")
            for p in plans:
                got = _pg_table(mig, cur, p)
                if got is None:
                    continue
                dst.execute(f'DELETE FROM "{p["table"]}"')
                names = p["names"]
                cols_sql = ", ".join('"' + c + '"' for c in names)
                dst.executemany(f'INSERT INTO "{p["table"]}" ({cols_sql}) VALUES ({", ".join("?" for _ in names)})', [list(r) for r in got[1].values()])
                snaps[p["table"]] = got[0]
            dst.execute("COMMIT")
        dst.close()
        save_base(snaps, complete=True)
        print("this PC's file now equals the cloud's copy (a backup of the old file is in backups/)")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
