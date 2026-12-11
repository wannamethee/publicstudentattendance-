"""
failover.py - two servers, one database: the cloud server (Render) normally, the school PC when the cloud is down.

Both servers run this same program against the same Postgres (Supabase). Exactly ONE of them answers /api requests
at a time (exam submissions use a lock that lives in one process, and filestore.py assumes one writer); the other
answers 503 {"standby": true, "active": ..., "active_url": ...} so the web app moves over. The table
`server_control` (one row) says which one is active.

Who switches (SGS_ROLE tells each server what it is):
  school  probes the cloud (SGS_PEER_URL/api/health) every PROBE_S seconds. That also keeps a free Render service
          awake while the school PC is on. After DOWN_AFTER failed probes in a row it takes over; once the cloud has
          answered BACK_AFTER probes in a row it hands back.
  cloud   never takes over from a live school PC; only when the school PC's heartbeat is older than STALE_S (the PC
          was switched off while it was the active one), or when a switch was left half-done.
A switch is two steps: active = '' (both refuse), wait SWITCH_PAUSE_S so requests already running finish and both
caches expire, then active = target. Each step is a compare-and-set on `epoch`, so two switches never interleave.

Two ways to run it (SGS_PRIMARY):
  not set         both servers run on the same Postgres; the school PC is the spare (probes the cloud, takes over when it is down)
  SGS_PRIMARY=school  the school PC is the main server on its own SQLite file (fast) and cloudsync.py copies the changed
                  tables to Supabase; the cloud server is the spare on that copy. The cloud takes over when the PC has been
                  silent for STALE_S; when the PC is back it merges what was typed on the cloud into its file
                  (cloudsync.apply_takeover) and takes over again. The PC keeps serving its own network when it cannot
                  reach Supabase (SGS_CLOUD_URL is then only the control channel, SGS_DATABASE_URL stays unset).

Switched on only when SGS_ROLE is 'cloud' or 'school' and SGS_DATABASE_URL (or SGS_CLOUD_URL) is set; otherwise every function here
says "this server serves" and nothing else happens (the school PC on SQLite, the tests, a single cloud server).

Environment:
  SGS_ROLE        cloud | school
  SGS_SELF_URL    this server's public address (https://...onrender.com or the school's ngrok address)
  SGS_PEER_URL    the other server's public address (needed on the school PC: it probes the cloud there)
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent
ROLES = ("cloud", "school")
CACHE_S = 2.0
SWITCH_PAUSE_S = 5.0


def _env_num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


HEARTBEAT_S = _env_num("SGS_FAILOVER_HEARTBEAT_S", 20.0)
STALE_S = _env_num("SGS_FAILOVER_STALE_S", 300)
STUCK_S = 60
PROBE_S = _env_num("SGS_FAILOVER_PROBE_S", 60.0)
PROBE_TIMEOUT_S = _env_num("SGS_FAILOVER_PROBE_TIMEOUT_S", 90.0)   # a sleeping free Render service wakes in ~1 min
DOWN_AFTER = int(_env_num("SGS_FAILOVER_DOWN_AFTER", 3))
BACK_AFTER = int(_env_num("SGS_FAILOVER_BACK_AFTER", 10))
ALWAYS_OPEN = ("/api/health", "/api/v1/server-status")

_lock = threading.RLock()
_conn = None
_cache: Dict[str, Any] = {"at": 0.0, "state": None}
_prepared_epoch: Optional[int] = None   # this server got ready (fresh files) for this switch; it serves only then
_probe = {"fail": 0, "ok": 0, "last": None, "last_error": ""}
_stop = threading.Event()
_thread: Optional[threading.Thread] = None
CRITICAL_ACTIVATE = []      # run first when this server becomes the active one; an exception CANCELS the switch
_next_try = 0.0             # after a cancelled take-over the school PC waits before it tries again
ON_ACTIVATE = []            # callables run when this server becomes the active one (not at first start)
ON_DEACTIVATE = []          # callables run just before this server hands over (it is still the only writer)
probe_fn = None             # tests replace the HTTP probe


ROLE_OVERRIDE: Optional[str] = None   # tests run a "cloud" and a "school" copy of this module in one process
SELF_URL_OVERRIDE: Optional[str] = None


def role() -> str:
    r = (ROLE_OVERRIDE or os.environ.get("SGS_ROLE", "")).strip().lower()
    return r if r in ROLES else ""


def _url() -> str:
    """The Postgres that holds server_control: the data itself (cloud server) or SGS_CLOUD_URL (a school PC on SQLite)."""
    return os.environ.get("SGS_DATABASE_URL", "").strip() or os.environ.get("SGS_CLOUD_URL", "").strip()


def enabled() -> bool:
    return bool(role()) and bool(_url())


def primary_name() -> str:
    return "school" if school_primary() else ""


def school_primary() -> bool:
    return os.environ.get("SGS_PRIMARY", "").strip().lower() == "school"


def is_primary() -> bool:
    """This server is the main one (only the school PC can be)."""
    return role() == "school" and school_primary()


def _log(level: str, msg: str) -> None:
    print(f"[{level}] failover({role() or '-'}): {msg}", flush=True)


def _db():
    """One autocommit connection of its own (not the app's pool): it is used every few seconds."""
    global _conn
    import psycopg
    if _conn is None or _conn.closed or _conn.broken:
        _conn = psycopg.connect(_url(), autocommit=True, connect_timeout=10,
                                application_name=f"sgs_failover_{role()}")
        _conn.execute("""CREATE TABLE IF NOT EXISTS server_control (
            id INTEGER PRIMARY KEY CHECK (id = 1), active TEXT NOT NULL, epoch BIGINT NOT NULL DEFAULT 0,
            changed_at TIMESTAMPTZ NOT NULL DEFAULT now(), changed_by TEXT, reason TEXT,
            heartbeat_cloud TIMESTAMPTZ, heartbeat_school TIMESTAMPTZ, url_cloud TEXT, url_school TEXT)""")
        _conn.execute("ALTER TABLE server_control ADD COLUMN IF NOT EXISTS wanted TEXT")      # asked for by an admin
        _conn.execute("ALTER TABLE server_control ADD COLUMN IF NOT EXISTS hold BOOLEAN NOT NULL DEFAULT false")
        _conn.execute("ALTER TABLE server_control ENABLE ROW LEVEL SECURITY")
        _conn.execute("INSERT INTO server_control (id, active, changed_by, reason) VALUES (1, %s, %s, 'first start') "
                      "ON CONFLICT (id) DO NOTHING", ("school" if is_primary() else "cloud", role()))
    return _conn


def _read() -> Dict[str, Any]:
    row = _db().execute("""SELECT active, epoch, changed_at, changed_by, reason, url_cloud, url_school,
            extract(epoch FROM now() - changed_at), extract(epoch FROM now() - heartbeat_cloud),
            extract(epoch FROM now() - heartbeat_school), wanted, hold FROM server_control WHERE id = 1""").fetchone()
    keys = ("active", "epoch", "changed_at", "changed_by", "reason", "url_cloud", "url_school",
            "changed_ago", "cloud_seen_ago", "school_seen_ago", "wanted", "hold")
    st = dict(zip(keys, row))
    st["changed_at"] = st["changed_at"].isoformat() if st["changed_at"] else None
    for k in ("changed_ago", "cloud_seen_ago", "school_seen_ago"):
        st[k] = float(st[k]) if st[k] is not None else None
    return st


def state(force: bool = False) -> Optional[Dict[str, Any]]:
    """The control row, cached CACHE_S seconds. None when the database cannot be read."""
    if not enabled():
        return None
    now = time.monotonic()
    with _lock:
        if not force and _cache["state"] is not None and now - _cache["at"] < CACHE_S:
            return _cache["state"]
        try:
            st = _read()
        except Exception as e:
            _log("WARN", f"cannot read server_control: {e}")
            global _conn
            _conn = None
            return _cache["state"]                     # keep the last known answer through a short DB hiccup
        _cache.update(at=now, state=st)
        return st


def serving() -> bool:
    """Should this server answer /api requests now? Only the active one, and only once it is ready for this switch."""
    if not enabled():
        return True
    st = state()
    if not st:
        return is_primary()     # the control table cannot be read (no internet): the main server keeps serving its own network
    return st["active"] == role() and _prepared_epoch == st["epoch"]


def _prepare(epoch: int) -> None:
    """Becoming the active server: bring local copies up to date BEFORE answering anything."""
    global _prepared_epoch
    with _lock:
        if _prepared_epoch == epoch:
            return
        for fn in CRITICAL_ACTIVATE:        # not caught: a failure here cancels the switch (switch_to)
            fn()
        for fn in ON_ACTIVATE:
            try:
                fn()
            except Exception as e:
                _log("WARN", f"on activate: {e}")
        _prepared_epoch = epoch
        _log("INFO", "this server is active now")


def gate(path: str) -> Optional[Dict[str, Any]]:
    """None = go on; otherwise the 503 body for a server that is not the active one."""
    if not enabled() or not path.startswith("/api/") or path in ALWAYS_OPEN or serving():
        return None
    st = state() or {}
    active = st.get("active") or ""
    url = st.get(f"url_{active}") if active in ROLES else None
    msg = ("ระบบกำลังสลับเครื่อง กรุณารอสักครู่แล้วลองใหม่" if not active else
           f"ระบบย้ายไปทำงานที่{'เซิร์ฟเวอร์คลาวด์' if active == 'cloud' else 'เครื่องของโรงเรียน'} หน้าเว็บจะเปลี่ยนให้เอง")
    return {"detail": msg, "standby": True, "active": active, "active_url": url, "role": role()}


def info() -> Dict[str, Any]:
    """For /api/health and /api/v1/server-status (no secrets)."""
    if not enabled():
        return {"failover": False}
    st = state() or {}
    return {"failover": True, "role": role(), "active": st.get("active"), "serving": serving(),
            "url_cloud": st.get("url_cloud"), "url_school": st.get("url_school"), "changed_at": st.get("changed_at"),
            "reason": st.get("reason"), "wanted": st.get("wanted"), "hold": st.get("hold"), "primary": primary_name(),
            "probe": dict(_probe) if role() == "school" else None}


def _heartbeat() -> None:
    col = "heartbeat_cloud" if role() == "cloud" else "heartbeat_school"
    url_col = "url_cloud" if role() == "cloud" else "url_school"
    self_url = (SELF_URL_OVERRIDE or os.environ.get("SGS_SELF_URL", "")).strip().rstrip("/") or None
    _db().execute(f"UPDATE server_control SET {col} = now(), {url_col} = coalesce(%s, {url_col}) WHERE id = 1", (self_url,))


def switch_to(target: str, reason: str) -> bool:
    """Two-step switch (see the module text). False when someone else changed the row meanwhile."""
    if target not in ROLES:
        raise ValueError(target)
    with _lock:
        st = state(force=True)
        if not st:
            return False
        if st["active"] == target:
            return True
        leaving = st["active"] == role()
        if leaving:
            for fn in ON_DEACTIVATE:                   # e.g. the last filestore sweep while still the only writer
                try:
                    fn()
                except Exception as e:
                    _log("WARN", f"before hand-over: {e}")
        cur = _db().execute("UPDATE server_control SET active = '', epoch = epoch + 1, changed_at = now(), "
                            "changed_by = %s, reason = %s WHERE id = 1 AND epoch = %s RETURNING epoch",
                            (role(), f"switching to {target}: {reason}", st["epoch"])).fetchone()
        if not cur:
            return False
        _log("INFO", f"switching {st['active'] or '-'} -> {target} ({reason}); both servers pause {SWITCH_PAUSE_S:.0f} s")
        _cache["state"] = None
    time.sleep(SWITCH_PAUSE_S)
    if target == role():
        try:
            _prepare(cur[0] + 1)                      # ready before the flag says so
        except Exception as e:
            global _next_try
            _next_try = time.time() + 120
            _log("WARN", f"cannot take over ({type(e).__name__}: {e}); {st['active'] or 'the other server'} keeps serving")
            with _lock:
                _db().execute("UPDATE server_control SET active = %s, epoch = epoch + 1, changed_at = now(), changed_by = %s, "
                              "reason = %s WHERE id = 1 AND epoch = %s",
                              (st["active"], role(), f"take-over by {role()} cancelled: {e}"[:200], cur[0]))
                _cache["state"] = None
            return False
    with _lock:
        done = _db().execute("UPDATE server_control SET active = %s, epoch = epoch + 1, changed_at = now(), "
                             "changed_by = %s, reason = %s WHERE id = 1 AND epoch = %s RETURNING epoch",
                             (target, role(), reason, cur[0])).fetchone()
        _cache["state"] = None
    if done:
        _log("INFO", f"active server is now: {target}")
    return bool(done)


def _probe_peer() -> bool:
    """True when the cloud server answers its health check as our program (any HTTP error page = down)."""
    if probe_fn is not None:
        return probe_fn()
    peer = os.environ.get("SGS_PEER_URL", "").strip().rstrip("/")
    if not peer:
        return True                                    # nothing to watch: never take over on our own
    try:
        req = urllib.request.Request(peer + "/api/health", headers={"User-Agent": "sgs-failover"})
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT_S) as r:
            body = json.loads(r.read(65536).decode("utf-8"))
        ok = r.status == 200 and body.get("status") == "ok" and (body.get("failover") or {}).get("role") == "cloud"
        _probe["last_error"] = "" if ok else f"unexpected answer {str(body)[:120]}"
        return ok
    except Exception as e:
        _probe["last_error"] = f"{type(e).__name__}: {e}"[:200]
        return False


def tick(now_probe: bool = True) -> None:
    """One round of the background loop (tests call it directly)."""
    global _prepared_epoch
    _heartbeat()
    st = state(force=True)
    if not st:
        return
    ok = None
    if role() == "school" and now_probe:
        ok = _probe_peer()
        _probe["last"] = datetime.now().isoformat(timespec="seconds")
        _probe["ok"], _probe["fail"] = (_probe["ok"] + 1, 0) if ok else (0, _probe["fail"] + 1)
    wanted = st.get("wanted")
    if wanted in ROLES and wanted != st["active"]:
        # an admin asked for a server: the active one hands over itself (it sends its last files first); if the
        # cloud is the active one but not answering, the school PC goes ahead
        if (st["active"] == role() or (st["active"] == "" and wanted == role())
                or (role() == "school" and wanted == "school" and st["active"] == "cloud" and _probe["fail"] >= 1)):
            switch_to(wanted, "asked for by an admin" + (" (held)" if st.get("hold") else ""))
    elif wanted in ROLES and not st.get("hold"):
        _db().execute("UPDATE server_control SET wanted = NULL WHERE id = 1 AND wanted = %s", (wanted,))
    st = state(force=True)
    # on hold (an admin chose the server) the school PC does not switch by itself; the cloud still steps in when the
    # school PC has gone silent, because otherwise nobody would answer at all
    if is_primary():
        if not st.get("hold") and time.time() >= _next_try:
            if st["active"] == "cloud":
                import cloudsync
                plan = cloudsync.takeover_plan()
                if plan["ready"]:
                    switch_to("school", "the school PC is back")
            elif st["active"] == "" and (st["changed_ago"] or 0) > STUCK_S:
                switch_to("school", "a switch was left half-done")
    elif role() == "school" and ok is not None and not st.get("hold"):
        if st["active"] == "cloud" and _probe["fail"] >= DOWN_AFTER:
            switch_to("school", f"cloud did not answer {_probe['fail']} checks: {_probe['last_error']}")
        elif st["active"] == "school" and _probe["ok"] >= BACK_AFTER:
            switch_to("cloud", f"cloud answered {_probe['ok']} checks in a row")
        elif st["active"] == "" and (st["changed_ago"] or 0) > STUCK_S:
            switch_to("cloud" if ok else "school", "a switch was left half-done")
    elif role() == "cloud":
        if st["active"] == "school" and (st["school_seen_ago"] is None or st["school_seen_ago"] > STALE_S):
            switch_to("cloud", f"school PC silent for {int(st['school_seen_ago'] or 0)} s")
        elif st["active"] == "" and (st["changed_ago"] or 0) > STUCK_S:
            switch_to("cloud", "a switch was left half-done")
    st = state(force=True)
    if st and st["active"] == role() and _prepared_epoch != st["epoch"]:
        if is_primary() and _prepared_epoch is None:
            _prepared_epoch = st["epoch"]              # this process started before it could read the table: it IS the main server
        else:
            _prepare(st["epoch"])                      # the other server handed over to us


def _busy() -> bool:
    """A switch is under way or this server still has to get ready: check every 2 s instead of every 20 s."""
    st = _cache.get("state") or {}
    return st.get("active") == "" or (st.get("active") == role() and _prepared_epoch != st.get("epoch"))


def _loop() -> None:
    last_probe = 0.0
    while not _stop.wait(0 if last_probe == 0.0 else (2.0 if _busy() else HEARTBEAT_S)):
        try:
            due = time.monotonic() - last_probe >= PROBE_S or last_probe == 0.0
            if due:
                last_probe = time.monotonic()
            tick(now_probe=due)
        except Exception as e:
            _log("WARN", f"tick failed: {e}")
            global _conn
            _conn = None


def start() -> None:
    """Call once at start-up (main.py)."""
    global _thread, _prepared_epoch
    if not enabled() or (_thread and _thread.is_alive()):
        return
    try:
        _heartbeat()
        st = state(force=True) or {}
        if is_primary() and st.get("reason") == "first start" and st.get("active") != "school":
            # the cloud server was created first and wrote the row: the school PC is the main server from now on
            _db().execute("UPDATE server_control SET active = 'school', epoch = epoch + 1, changed_at = now(), changed_by = 'school', "
                          "reason = 'the school PC is the main server' WHERE id = 1 AND epoch = %s", (st["epoch"],))
            st = state(force=True) or st
        if st.get("active") == role():
            _prepared_epoch = st["epoch"]              # a fresh process: main.py has just filled the disk from the DB
        _log("INFO", f"started; active server: {st.get('active') or '-'}")
    except Exception as e:
        _log("WARN", f"start: {e}")
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="failover", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()


def request(target: Optional[str], hold: bool) -> Dict[str, Any]:
    """Admin: ask for a server (the servers do the switch themselves within about 20 s). target None = automatic."""
    if target is not None and target not in ROLES:
        raise ValueError("cloud or school")
    _db().execute("UPDATE server_control SET wanted = %s, hold = %s WHERE id = 1", (target, bool(target) and hold))
    _cache["state"] = None
    return _read()


# ----------------------------------------------------------------------------- what changes on a switch
def reset_local_copies() -> None:
    """Becoming active after a while as standby: files on this disk may be older than the database.
    ปพ.5 files and page images are moved aside (rebuilt from the DB when opened), photos etc. re-read from the DB."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = ROOT / "outputs"
    moved = 0
    if out.is_dir():
        dest = ROOT / "backups" / "before_switch" / stamp
        for p in list(out.glob("*.xlsx")) + list(out.glob("*.pdf")):
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dest / p.name))
            moved += 1
    shutil.rmtree(ROOT / "data" / "pdf_page_cache", ignore_errors=True)
    import filestore
    if filestore.enabled():
        filestore.reset()
        filestore.hydrate()
    _log("INFO", f"local copies refreshed ({moved} ปพ.5 files moved to backups/before_switch/{stamp})")


def _final_sweep() -> None:
    import filestore
    if filestore.enabled():
        filestore.sweep(standby_ok=True)


def _school_takeover() -> None:
    """The main school PC takes over again: merge what was typed on the cloud into its file (raises = cancelled)."""
    if is_primary():
        import cloudsync
        if cloudsync.enabled():
            cloudsync.apply_takeover()


def _cloud_prepare() -> None:
    """The cloud takes over from the main school PC: its id counters jump so its new rows never share an id with the PC's."""
    if role() == "cloud" and school_primary():
        import cloudsync
        cloudsync.bump_cloud_sequences()


def _final_push() -> None:
    """The main school PC hands over: its last changes go to Supabase while it is still the only writer."""
    if is_primary():
        import cloudsync
        if cloudsync.enabled():
            cloudsync.push(expect_active=("school", "", "cloud"))


CRITICAL_ACTIVATE.append(_school_takeover)
ON_ACTIVATE.append(reset_local_copies)
ON_ACTIVATE.append(_cloud_prepare)
ON_DEACTIVATE.append(_final_sweep)
ON_DEACTIVATE.append(_final_push)


def main(argv) -> int:
    """python failover.py status | use cloud|school [--hold] | auto      (needs SGS_DATABASE_URL)"""
    import sys
    global ROLE_OVERRIDE
    import cloud_config
    cloud_config.load()
    ROLE_OVERRIDE = ROLE_OVERRIDE or "school"          # only to pass enabled(); this command never serves
    if not _url():
        print("set SGS_DATABASE_URL (or SGS_CLOUD_URL) first")
        return 2
    if not argv or argv[0] == "status":
        st = _read()
    elif argv[0] == "use" and len(argv) >= 2:
        st = request(argv[1], "--hold" in argv)
    elif argv[0] == "auto":
        st = request(None, False)
    else:
        print(main.__doc__)
        return 2
    for k in ("active", "wanted", "hold", "reason", "changed_at", "url_cloud", "url_school", "cloud_seen_ago", "school_seen_ago"):
        print(f"  {k:16} {st.get(k)}")
    return 0


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
