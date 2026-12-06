"""
filestore.py - a durable copy of the "source" files, kept in the same Postgres (Supabase) as the data.

Why: a cloud server's own disk is wiped on every restart/deploy, but a few folders hold files nobody can rebuild
(student photos, exam pictures, home-visit photos, the exam timetable image, the school logo, uploaded originals).
The program keeps reading and writing those folders on the local disk exactly as before (about 40 places use Path,
PIL, glob, os.replace, FileResponse ...), and this module mirrors them into the table `app_files`:

    hydrate()  at start-up: DB -> disk, only files that are missing (or older) on disk
    sweep()    after changes:  disk -> DB (new / changed files) and DB rows of files that were deleted

Only when SGS_DATABASE_URL is set (the same switch that moves the data to Postgres). Without it everything here is a
no-op and the school PC works as before.

NOT mirrored on purpose:
  outputs/            ปพ.5 Excel/PDF are rebuilt from the database (main.rebuild_course_porpor5 / ensure_standby_excel_file)
  data/pdf_page_cache a cache
  output/             exported Word reports, rebuilt on demand

Safety rules (a wrong delete of the copy is the one thing that must never happen):
  * a DB row is deleted only for a file this process has seen on disk, and only after it has been missing for
    GONE_GRACE_S seconds (a restore that empties a folder and refills it must not wipe the copy);
  * more than MASS_DELETE_MIN deletions that are also over half of all rows are refused;
  * if hydrate() failed, `known` stays empty, so nothing can be deleted;
  * a file that changes while it is being read is skipped and picked up by the next sweep;
  * ONE writer: two servers sharing one database and both sweeping would overwrite each other's files.

Command line (run from the project folder; reads SGS_DATABASE_URL or --url):
    python filestore.py status
    python filestore.py push   [--root DIR]     # disk -> DB, never deletes
    python filestore.py pull   [--root DIR]     # DB -> disk, only missing/older files
    python filestore.py verify [--root DIR]     # compare every file by SHA-256, exit 1 on any difference
"""
from __future__ import annotations

import argparse
import hashlib
import os
import stat as _stat
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(os.environ.get("SGS_FILESTORE_ROOT") or Path(__file__).resolve().parent)

TRACKED = ("uploads", "data/student_photos", "data/exam_images", "data/exam_photos", "data/home_visits",
           "data/exam_timetables")
# single files in the program folder that are data, not code. lesson_topics.json = the Academic Hub topic library
# the school is licensed to use (ตัวช่วย AI): never in git or in an image, so the cloud server gets it from here.
TRACKED_FILES = ("lesson_topics.json",)
MAX_FILE_BYTES = 16 * 1024 * 1024                                             # one file (logos may be up to 50 MB in the UI)
MAX_TOTAL_BYTES = int(float(os.environ.get("SGS_FILESTORE_MAX_MB", "250")) * 1024 * 1024)  # of the 500 MB Free database
GONE_GRACE_S = 30.0          # a file must stay missing this long before its copy is deleted
MASS_DELETE_MIN = 20
SWEEP_INTERVAL_S = 15.0
SOON_MIN_GAP_S = 1.0
_SKIP_SUFFIX = (".tmp", ".part", ".lock", ".crdownload")

_lock = threading.RLock()
_known: Dict[str, Tuple[int, int, str]] = {}      # path -> (size, mtime_ns, sha256) of what the DB holds
_missing_since: Dict[str, float] = {}
_skipped: Dict[str, Tuple[int, int]] = {}         # refused for the budget: do not re-read every 15 s until it changes
_warned: set = set()
_last_sweep = 0.0
_last_result: Dict[str, Any] = {}
_stop = threading.Event()
_thread: Optional[threading.Thread] = None
ACTIVE_CHECK = None          # failover.serving: a standby server never writes the copy (it may hold old files)


def _url() -> str:
    """The data's Postgres, or on the main school PC (data on SQLite) the cloud copy it feeds (SGS_CLOUD_URL)."""
    return os.environ.get("SGS_DATABASE_URL", "").strip() or os.environ.get("SGS_CLOUD_URL", "").strip()


def enabled() -> bool:
    return bool(_url()) and os.environ.get("SGS_FILESTORE", "1") != "0"


def _log(level: str, msg: str) -> None:
    print(f"[{level}] filestore: {msg}", flush=True)


def _warn_once(key: str, msg: str) -> None:
    if key not in _warned:
        _warned.add(key)
        _log("WARN", msg)


def _connect():
    import psycopg
    return psycopg.connect(_url(), connect_timeout=10, autocommit=False)


def _ensure_table(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS app_files (
        path TEXT PRIMARY KEY, content BYTEA NOT NULL, size BIGINT NOT NULL, sha256 TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    # no policy on purpose: if the Data API is ever switched on, the public keys must not see the files
    conn.execute("ALTER TABLE app_files ENABLE ROW LEVEL SECURITY")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _iso_from_ns(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).isoformat(timespec="microseconds")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_key(key: str) -> bool:
    """Only paths inside the tracked folders (a tampered row must not write elsewhere)."""
    if not key or key.startswith("/") or "\\" in key or "\x00" in key:
        return False
    parts = key.split("/")
    if any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        return False
    return key in TRACKED_FILES or any(key.startswith(t + "/") for t in TRACKED)


def _scan() -> Dict[str, Tuple[int, int, Path]]:
    out: Dict[str, Tuple[int, int, Path]] = {}
    for rel in TRACKED:
        base = ROOT / rel
        if not base.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(base):
            for fn in files:
                if fn.startswith(".") or fn.lower().endswith(_SKIP_SUFFIX):
                    continue
                p = Path(dirpath) / fn
                try:
                    st = p.stat()
                except OSError:
                    continue
                if not _stat.S_ISREG(st.st_mode):
                    continue
                out[p.relative_to(ROOT).as_posix()] = (st.st_size, st.st_mtime_ns, p)
    for name in TRACKED_FILES:
        p = ROOT / name
        try:
            st = p.stat()
        except OSError:
            continue
        if _stat.S_ISREG(st.st_mode):
            out[name] = (st.st_size, st.st_mtime_ns, p)
    return out


def _write_atomic(dest: Path, data: bytes) -> os.stat_result:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name("." + dest.name + ".hyd.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return dest.stat()


# ----------------------------------------------------------------------------- DB -> disk
def hydrate() -> Dict[str, Any]:
    """Bring the disk up to date from the database. Never deletes anything on disk."""
    res = {"rows": 0, "written": 0, "kept_local": 0, "same": 0, "skipped_unsafe": 0, "bytes": 0}
    if not enabled():
        return {"enabled": False}
    with _lock:
        with _connect() as conn:
            _ensure_table(conn)
            rows = conn.execute("SELECT path, size, sha256, updated_at FROM app_files ORDER BY path").fetchall()
            conn.commit()
            res["rows"] = len(rows)
            local = _scan()
            need: List[str] = []
            for path, size, sha, upd in rows:
                if not _safe_key(path):
                    res["skipped_unsafe"] += 1
                    continue
                lp = local.get(path)
                if lp is None:
                    need.append(path)
                    continue
                lsize, lmt, p = lp
                if lsize == size and _sha_file(p) == sha:
                    _known[path] = (lsize, lmt, sha)
                    res["same"] += 1
                elif _iso_from_ns(lmt) > upd:
                    res["kept_local"] += 1          # newer on disk: the next sweep uploads it
                else:
                    need.append(path)
            for i in range(0, len(need), 25):
                batch = need[i:i + 25]
                for path, content, sha in conn.execute(
                        "SELECT path, content, sha256 FROM app_files WHERE path = ANY(%s)", (batch,)).fetchall():
                    data = bytes(content)
                    if _sha(data) != sha:
                        _log("ERROR", f"{path}: the stored copy does not match its checksum - not written")
                        continue
                    st = _write_atomic(ROOT / path, data)
                    _known[path] = (st.st_size, st.st_mtime_ns, sha)
                    res["written"] += 1
                    res["bytes"] += len(data)
            conn.commit()
    return res


# ----------------------------------------------------------------------------- disk -> DB
def reset() -> None:
    """Forget what this process knew about the copy (before hydrate() when this server takes over)."""
    with _lock:
        _known.clear(); _missing_since.clear(); _skipped.clear(); _warned.clear()


def sweep(*, allow_delete: bool = True, force_delete: bool = False, standby_ok: bool = False) -> Dict[str, Any]:
    """Upload new/changed files, delete the copy of files that are gone. Returns what happened."""
    global _last_sweep, _last_result
    if not enabled():
        return {"enabled": False}
    if not standby_ok and ACTIVE_CHECK is not None and not ACTIVE_CHECK():
        return {"standby": True}
    with _lock:
        res: Dict[str, Any] = {"uploaded": 0, "deleted": 0, "unchanged": 0, "skipped_big": 0, "over_budget": 0,
                               "blocked_deletes": 0, "error": ""}
        now = time.time()
        local = _scan()
        todo: List[Tuple[str, Path, int, int]] = []
        for key, (size, mt, p) in local.items():
            k = _known.get(key)
            if k and k[0] == size and k[1] == mt:
                res["unchanged"] += 1
                continue
            if _skipped.get(key) == (size, mt):
                res["over_budget"] += 1
                continue
            if size > MAX_FILE_BYTES:
                res["skipped_big"] += 1
                _warn_once("big:" + key, f"{key} is {size / 1048576:.1f} MB (limit {MAX_FILE_BYTES // 1048576} MB): not copied to the database")
                continue
            todo.append((key, p, size, mt))
        for key in list(_missing_since):
            if key in local:
                del _missing_since[key]
        gone = [k for k in _known if k not in local]
        for k in gone:
            _missing_since.setdefault(k, now)
        confirmed = [k for k in gone if allow_delete and (force_delete or now - _missing_since[k] >= GONE_GRACE_S)]
        if confirmed and not force_delete and len(confirmed) > MASS_DELETE_MIN and len(confirmed) * 2 > len(_known):
            res["blocked_deletes"] = len(confirmed)
            _log("ERROR", f"{len(confirmed)} of {len(_known)} files vanished from the disk: copy NOT deleted "
                          f"(run `python filestore.py pull` to restore the disk, or `push` after checking)")
            confirmed = []
        if not todo and not confirmed:
            _last_sweep, _last_result = time.time(), res
            return res
        try:
            cand: List[Tuple[str, bytes, int, int, str]] = []        # (key, data, size, mtime_ns, sha256)
            for key, p, size, mt in todo:
                try:
                    data = p.read_bytes()
                    st2 = p.stat()
                except OSError:
                    continue
                if (st2.st_size, st2.st_mtime_ns) != (size, mt) or len(data) != size:
                    continue                                    # being written right now: next sweep
                cand.append((key, data, size, mt, _sha(data)))
            new_known: Dict[str, Tuple[int, int, str]] = {}
            up_rows: List[Tuple[str, bytes, int, str, str]] = []
            if cand or confirmed:
                with _connect() as conn:
                    _ensure_table(conn)
                    if confirmed:
                        conn.execute("DELETE FROM app_files WHERE path = ANY(%s)", (confirmed,))   # first: frees budget
                    if cand:
                        have = {p: (sz, h) for p, sz, h in conn.execute(
                            "SELECT path, size, sha256 FROM app_files WHERE path = ANY(%s)", ([c[0] for c in cand],)).fetchall()}
                        # the budget is judged on what the DATABASE holds, not on what this process remembers
                        total = int(conn.execute("SELECT coalesce(sum(size), 0) FROM app_files").fetchone()[0])
                        for key, data, size, mt, sha in cand:
                            old = have.get(key)
                            if old and old[1] == sha:
                                new_known[key] = (size, mt, sha)       # same bytes already stored (only a time stamp changed)
                                res["unchanged"] += 1
                                continue
                            if total - (old[0] if old else 0) + size > MAX_TOTAL_BYTES:
                                res["over_budget"] += 1
                                _skipped[key] = (size, mt)
                                _warn_once("budget:" + key, f"the copy would pass {MAX_TOTAL_BYTES // 1048576} MB: {key} NOT copied "
                                                            f"(raise SGS_FILESTORE_MAX_MB only after checking the 500 MB database limit)")
                                continue
                            total += size - (old[0] if old else 0)
                            up_rows.append((key, data, size, sha, _now_iso()))
                            new_known[key] = (size, mt, sha)
                        if up_rows:
                            with conn.cursor() as cur:
                                cur.executemany(
                                    "INSERT INTO app_files (path, content, size, sha256, updated_at) VALUES (%s, %s, %s, %s, %s) "
                                    "ON CONFLICT (path) DO UPDATE SET content = EXCLUDED.content, size = EXCLUDED.size, "
                                    "sha256 = EXCLUDED.sha256, updated_at = EXCLUDED.updated_at", up_rows)
                    conn.commit()
            _known.update(new_known)
            for k in confirmed:
                _known.pop(k, None)
                _missing_since.pop(k, None)
            if confirmed:
                _skipped.clear()                              # room was freed: refused files get another try
            res["uploaded"] = len(up_rows)
            res["deleted"] = len(confirmed)
        except Exception as e:                               # DB unreachable: keep everything, retry next time
            res["error"] = f"{type(e).__name__}: {e}"[:300]
            _log("WARN", f"sweep failed, will retry: {res['error']}")
        _last_sweep, _last_result = time.time(), res
        return res


def sweep_soon() -> Optional[Dict[str, Any]]:
    """For after a write request: sweep unless one ran in the last second (the timer thread covers the rest)."""
    if not enabled() or time.time() - _last_sweep < SOON_MIN_GAP_S:
        return None
    return sweep()


def _loop() -> None:
    while not _stop.wait(SWEEP_INTERVAL_S):
        try:
            r = sweep()
            if r.get("uploaded") or r.get("deleted"):
                _log("INFO", f"copy updated: +{r['uploaded']} -{r['deleted']}")
        except Exception as e:
            _log("WARN", f"timer sweep failed: {e}")


def start_background() -> None:
    global _thread
    if not enabled() or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="filestore-sweep", daemon=True)
    _thread.start()


def stop_background(final_sweep: bool = True) -> None:
    _stop.set()
    if final_sweep and enabled():
        try:
            sweep()
        except Exception as e:
            _log("WARN", f"final sweep failed: {e}")


def status() -> Dict[str, Any]:
    out: Dict[str, Any] = {"enabled": enabled(), "root": str(ROOT), "known_files": len(_known),
                           "known_bytes": sum(v[0] for v in _known.values()), "last_sweep": _last_sweep,
                           "last_result": dict(_last_result)}
    if enabled():
        try:
            with _connect() as conn:
                _ensure_table(conn)
                n, b = conn.execute("SELECT count(*), coalesce(sum(size), 0) FROM app_files").fetchone()
                conn.commit()
            out.update(db_rows=int(n), db_bytes=int(b))
        except Exception as e:
            out["db_error"] = f"{type(e).__name__}: {e}"[:200]
    return out


def verify() -> Dict[str, Any]:
    """Compare disk and database by SHA-256 (read-only)."""
    only_disk, only_db, differ, same = [], [], [], 0
    with _connect() as conn:
        _ensure_table(conn)
        db = {p: (s, h) for p, s, h in conn.execute("SELECT path, size, sha256 FROM app_files").fetchall()}
        conn.commit()
    local = _scan()
    for key, (size, _mt, p) in local.items():
        if size > MAX_FILE_BYTES:
            continue
        if key not in db:
            only_disk.append(key)
        elif db[key][0] != size or db[key][1] != _sha_file(p):
            differ.append(key)
        else:
            same += 1
    only_db = [k for k in db if k not in local]
    return {"same": same, "only_on_disk": sorted(only_disk), "only_in_db": sorted(only_db), "differ": sorted(differ)}


def main(argv: List[str]) -> int:
    global ROOT
    ap = argparse.ArgumentParser(description="Mirror the source-file folders into Postgres")
    ap.add_argument("cmd", choices=["status", "push", "pull", "verify"])
    ap.add_argument("--root", help="project folder (default: this file's folder)")
    ap.add_argument("--url", help="postgresql:// URL (default: SGS_DATABASE_URL)")
    a = ap.parse_args(argv)
    if a.root:
        ROOT = Path(a.root).resolve()
    if a.url:
        os.environ["SGS_DATABASE_URL"] = a.url
    if not enabled():
        print("set SGS_DATABASE_URL (or --url) first")
        return 2
    if a.cmd == "status":
        print(status())
        return 0
    if a.cmd == "push":
        r = sweep(allow_delete=False)
        print(r)
        return 1 if r.get("error") else 0
    if a.cmd == "pull":
        print(hydrate())
        return 0
    v = verify()
    print(f"same {v['same']}, only on disk {len(v['only_on_disk'])}, only in DB {len(v['only_in_db'])}, differ {len(v['differ'])}")
    for k in ("only_on_disk", "only_in_db", "differ"):
        for x in v[k][:20]:
            print(f"  {k}: {x}")
    return 0 if not (v["only_on_disk"] or v["only_in_db"] or v["differ"]) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
