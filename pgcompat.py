r"""pgcompat: ให้โค้ดที่เรียก sqlite3 ทำงานกับ Postgres (Supabase) ได้ โดยแปลงคำสั่งตอนรัน

วิธีใช้: ในโมดูลที่ต้องรองรับ เปลี่ยน `import sqlite3` เป็น `import pgcompat as sqlite3`
- ตั้งตัวแปรสภาพแวดล้อม SGS_DATABASE_URL=postgresql://... เพื่อให้ school_archive.db หลักไปที่ Postgres
- ไฟล์อื่น (ไฟล์สำรองที่แตกออกมา ไฟล์ชั่วคราว) ยังเป็น SQLite จริง
- แปลงสิ่งที่ต่างกัน: ? -> %s, INSERT OR REPLACE / OR IGNORE, AUTOINCREMENT, PRAGMA ที่ใช้ตรวจคอลัมน์,
  LIKE -> ILIKE (SQLite ไม่สนตัวพิมพ์ใหญ่เล็กสำหรับ ASCII), CURRENT_TIMESTAMP -> เวลา UTC แบบข้อความเดียวกับ SQLite,
  row_factory = sqlite3.Row (เข้าถึงด้วยชื่อคอลัมน์ได้)
- ไม่รองรับ: sqlite3 backup API และการเปิดไฟล์ .db อื่นบน Postgres (งานสำรอง/กู้คืนไฟล์ต้องเขียนใหม่)
"""

from __future__ import annotations

import os
import re
import sqlite3 as _sqlite3
import threading
from typing import Any, Iterable, Optional

import psycopg

Row = _sqlite3.Row
Connection = _sqlite3.Connection  # annotation only: code uses it as a type hint
Cursor = _sqlite3.Cursor
Warning = _sqlite3.Warning
Error = (_sqlite3.Error, psycopg.Error)
DatabaseError = (_sqlite3.DatabaseError, psycopg.DatabaseError)
IntegrityError = (_sqlite3.IntegrityError, psycopg.IntegrityError)
OperationalError = (_sqlite3.OperationalError, psycopg.OperationalError)
ProgrammingError = (_sqlite3.ProgrammingError, psycopg.ProgrammingError)

_ROOT = os.path.dirname(os.path.abspath(__file__))
_LIVE_DB_ABS = os.path.join(_ROOT, "school_archive.db")
_ENV_URL = "SGS_DATABASE_URL"
_CURRENT_UTC = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"
_CURRENT_LOCAL = "to_char(now() AT TIME ZONE 'Asia/Bangkok', 'YYYY-MM-DD HH24:MI:SS')"
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")
_setup_lock = threading.Lock()
_setup_done: set = set()


class PgRow(tuple):
    """แถวที่เข้าถึงได้ทั้งด้วยตำแหน่งและชื่อคอลัมน์ (เหมือน sqlite3.Row)"""

    def __new__(cls, values, names):
        obj = super().__new__(cls, values)
        obj._names = list(names)
        return obj

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._names.index(key))
            except ValueError:
                raise IndexError("No item with that key") from None
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


def _strip_ident(name: str) -> str:
    name = name.strip()
    if name.startswith('"') and name.endswith('"'):
        return name[1:-1].replace('""', '"')
    return name


def _split_statements(sql: str) -> list[str]:
    """แยกคำสั่งด้วย ; นอกเครื่องหมายคำพูด (การ escape '' สลับสองครั้ง จึงไม่กระทบ)"""
    out, buf = [], []
    in_s = in_d = False
    for ch in sql:
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        if ch == ";" and not in_s and not in_d:
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []
        else:
            buf.append(ch)
    stmt = "".join(buf).strip()
    if stmt:
        out.append(stmt)
    return out


def _code_chunks(sql: str):
    """ให้ (เป็นส่วนคำพูด?, ข้อความ) สลับกัน เพื่อแปลงเฉพาะส่วนที่เป็น SQL"""
    pos = 0
    for m in _QUOTED.finditer(sql):
        yield False, sql[pos:m.start()]
        yield True, m.group(0)
        pos = m.end()
    yield False, sql[pos:]


def _map_code(sql: str, fn) -> str:
    return "".join(part if literal else fn(part) for literal, part in _code_chunks(sql))


class _Catalog:
    """ข้อมูลตารางที่ดึงจาก information_schema (เก็บไว้ในการเชื่อมต่อนั้น)"""

    def __init__(self, raw):
        self.raw = raw
        self._pk: dict[str, list[str]] = {}
        self._cols: dict[str, list[str]] = {}
        self._identity: dict[str, Optional[str]] = {}

    def invalidate(self) -> None:
        self._pk.clear()
        self._cols.clear()
        self._identity.clear()

    def columns(self, table: str) -> list[str]:
        if table not in self._cols:
            rows = self.raw.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
                (table,),
            ).fetchall()
            self._cols[table] = [r[0] for r in rows]
        return self._cols[table]

    def pk(self, table: str) -> list[str]:
        if table not in self._pk:
            rows = self.raw.execute(
                "SELECT kcu.column_name FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu "
                "ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema "
                "WHERE tc.table_schema = 'public' AND tc.table_name = %s AND tc.constraint_type = 'PRIMARY KEY' "
                "ORDER BY kcu.ordinal_position",
                (table,),
            ).fetchall()
            self._pk[table] = [r[0] for r in rows]
        return self._pk[table]

    def identity_pk(self, table: str) -> Optional[str]:
        if table not in self._identity:
            pks = self.pk(table)
            found = None
            if len(pks) == 1:
                row = self.raw.execute(
                    "SELECT is_identity FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s AND column_name = %s",
                    (table, pks[0]),
                ).fetchone()
                if row and row[0] == "YES":
                    found = pks[0]
            self._identity[table] = found
        return self._identity[table]


_INSERT_HEAD = re.compile(r"^\s*INSERT\s+(?:OR\s+(\w+)\s+)?INTO\s+(\"(?:[^\"]|\"\")+\"|[\w$]+)", re.I | re.S)
_REPLACE_HEAD = re.compile(r"^\s*REPLACE\s+INTO\s+(\"(?:[^\"]|\"\")+\"|[\w$]+)", re.I | re.S)
_PRAGMA_TABLE_INFO = re.compile(r"^\s*PRAGMA\s+table_info\s*\(\s*(\"(?:[^\"]|\"\")+\"|[\w$]+)\s*\)\s*$", re.I)


def _rewrite_minmax(sql: str) -> str:
    """MAX(a, b) / MIN(a, b) แบบสองค่าของ SQLite -> GREATEST / LEAST (MAX(col) แบบรวมค่ายังเป็นเดิม)"""
    out, i = [], 0
    pat = re.compile(r"\b(MAX|MIN)\s*\(", re.I)
    while True:
        m = pat.search(sql, i)
        if not m:
            out.append(sql[i:])
            break
        start = m.end()
        depth, j, comma, in_s = 1, start, False, False
        while j < len(sql) and depth:
            ch = sql[j]
            if ch == "'":
                in_s = not in_s
            elif not in_s:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                elif ch == "," and depth == 1:
                    comma = True
            j += 1
        inner = _rewrite_minmax(sql[start:j - 1])
        name = m.group(1)
        if comma:
            name = "GREATEST" if name.upper() == "MAX" else "LEAST"
        out.append(sql[i:m.start()])
        out.append(f"{name}({inner})")
        i = j
    return "".join(out)


def _translate(stmt: str, catalog: _Catalog, has_params: bool, named: bool = False) -> str:
    """แปลงคำสั่ง SQLite หนึ่งคำสั่งเป็น Postgres (ไม่รวม PRAGMA / BEGIN / COMMIT ซึ่งจัดการแยก)"""
    is_ddl = re.match(r"^\s*CREATE\s+TABLE", stmt, re.I) is not None

    def rewrite(part: str) -> str:
        part = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
                      "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", part, flags=re.I) if is_ddl else part
        part = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\b",
                      "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", part, flags=re.I) if is_ddl else part
        part = re.sub(r"\bAUTOINCREMENT\b", "", part, flags=re.I)
        if is_ddl:
            part = re.sub(r"\bBLOB\b", "BYTEA", part, flags=re.I)
            # SQLite keeps dates/times as text; the migrated tables use text too, so new tables must match
            part = re.sub(r"(?<=[\w\"])\s+(?:TIMESTAMP|DATETIME)\b", " TEXT", part, flags=re.I)
        if not re.match(r"^\s*(CREATE|ALTER|DROP)\b", stmt, re.I):
            part = re.sub(r"\bLIKE\b", "ILIKE", part, flags=re.I)
        part = re.sub(r"\bifnull\s*\(", "coalesce(", part, flags=re.I)
        part = re.sub(r"(\"(?:[^\"]|\"\")+\"|[\w.]+)\s+COLLATE\s+NOCASE\b", r"lower(\1)", part, flags=re.I)
        part = re.sub(r"\bCURRENT_TIMESTAMP\b", _CURRENT_UTC, part, flags=re.I)
        return part

    stmt = re.sub(r"datetime\(\s*'now'\s*,\s*'localtime'\s*\)", _CURRENT_LOCAL, stmt, flags=re.I)
    stmt = re.sub(r"datetime\(\s*'now'\s*\)", _CURRENT_UTC, stmt, flags=re.I)
    if not is_ddl:
        stmt = _rewrite_minmax(stmt)
    out = _map_code(stmt, rewrite)

    m = _REPLACE_HEAD.match(out)
    or_mode = None
    if m:
        or_mode = "REPLACE"
        out = "INSERT INTO " + out[m.start(1):]
    else:
        m = _INSERT_HEAD.match(out)
        if m and m.group(1):
            or_mode = m.group(1).upper()
            out = out[:m.start()] + "INSERT INTO " + out[m.start(2):]

    if or_mode == "REPLACE":
        tm = re.match(r"^\s*INSERT\s+INTO\s+(\"(?:[^\"]|\"\")+\"|[\w$]+)\s*\(([^)]*)\)", out, re.I | re.S)
        if tm:
            table = _strip_ident(tm.group(1))
            cols = [_strip_ident(c) for c in tm.group(2).split(",")]
            pk = catalog.pk(table)
            if pk:
                others = [c for c in catalog.columns(table) if c not in pk]
                sets = []
                for c in others:
                    if c in cols:
                        sets.append(f"{qi(c)} = EXCLUDED.{qi(c)}")
                    else:
                        sets.append(f"{qi(c)} = DEFAULT")
                conflict = f" ON CONFLICT ({', '.join(qi(c) for c in pk)}) "
                conflict += ("DO UPDATE SET " + ", ".join(sets)) if sets else "DO NOTHING"
                out = out.rstrip() + conflict
    elif or_mode == "IGNORE":
        if not re.search(r"\bON\s+CONFLICT\b", out, re.I):
            out = out.rstrip() + " ON CONFLICT DO NOTHING"

    if re.match(r"^\s*INSERT\b", out, re.I) and not re.search(r"\bRETURNING\b", out, re.I):
        tm = re.match(r"^\s*INSERT\s+INTO\s+(\"(?:[^\"]|\"\")+\"|[\w$]+)", out, re.I)
        if tm:
            ident = catalog.identity_pk(_strip_ident(tm.group(1)))
            if ident:
                out = out.rstrip() + f" RETURNING {qi(ident)}"

    if has_params:
        out = out.replace("%", "%%")
        if named:
            out = _map_code(out, lambda p: re.sub(r"(?<![:\w]):([A-Za-z_]\w*)", r"%(\1)s", p))
        else:
            out = _map_code(out, lambda p: p.replace("?", "%s"))
    if re.match(r"^\s*ALTER\s+TABLE\b", out, re.I):
        out = re.sub(r"\bADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS\b)", "ADD COLUMN IF NOT EXISTS ", out, flags=re.I)
    if re.match(r"^\s*(CREATE|ALTER|DROP)\b", out, re.I):
        catalog.invalidate()
    return out


def qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_SAVEPOINT = "sgs_stmt"


def _guarded(conn, action):
    """รันหนึ่งคำสั่งภายใน SAVEPOINT: ถ้าคำสั่งพัง จะย้อนเฉพาะคำสั่งนั้น (เหมือน SQLite)
    ไม่ทำให้ธุรกรรมทั้งหมดเสีย ซึ่ง Postgres จะทำถ้าไม่มี SAVEPOINT"""
    raw = conn._raw
    raw.execute(f"SAVEPOINT {_SAVEPOINT}")
    try:
        result = action()
    except Exception:
        raw.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
        raw.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
        raise
    raw.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
    return result


class PgCursor:
    def __init__(self, conn: "PgConnection"):
        self._conn = conn
        self._raw = conn._raw.cursor()
        self._syn_rows: Optional[list[tuple]] = None
        self._syn_names: list[str] = []
        self.lastrowid: Optional[int] = None
        self.rowcount: int = -1

    # ----- execution -----
    def execute(self, sql: str, params: Any = None):
        return self._run(sql, params)

    def executemany(self, sql: str, seq: Iterable):
        seq = list(seq)
        stmts = _split_statements(sql)
        if len(stmts) != 1:
            raise ProgrammingError("executemany ใช้ได้กับคำสั่งเดียว")
        translated = _translate(stmts[0], self._conn._catalog, True)
        self._syn_rows = None
        _guarded(self._conn, lambda: self._raw.executemany(translated, seq))
        self.rowcount = self._raw.rowcount
        return self

    def executescript(self, script: str):
        for stmt in _split_statements(script):
            self._run_one(stmt, None)
        return self

    def _run(self, sql: str, params: Any):
        stmts = _split_statements(sql)
        has_params = bool(params)
        if not stmts:
            self._syn_rows = []
            self._syn_names = []
            return self
        if len(stmts) > 1:
            for stmt in stmts[:-1]:
                self._run_one(stmt, None)
            return self._run_one(stmts[-1], params if has_params else None)
        return self._run_one(stmts[0], params if has_params else None)

    def _run_one(self, stmt: str, params: Any):
        head = stmt.lstrip()
        word = re.match(r"^(\w+)", head)
        kw = word.group(1).upper() if word else ""
        self.lastrowid = None
        self._syn_rows = None
        self._syn_names = []
        if kw == "PRAGMA":
            self._pragma(head)
            return self
        if kw == "BEGIN":
            self.rowcount = -1
            return self
        if kw in ("COMMIT", "END"):
            self._conn.commit()
            return self
        if kw == "ROLLBACK" and not re.match(r"^ROLLBACK\s+TO\b", head, re.I):
            self._conn.rollback()
            return self
        if kw in ("VACUUM", "ANALYZE"):
            return self
        sql2 = _translate(stmt, self._conn._catalog, params is not None, isinstance(params, dict))
        run = (lambda: self._raw.execute(sql2)) if params is None else (lambda: self._raw.execute(sql2, params))
        if kw in ("SELECT", "WITH"):
            run()
        else:
            _guarded(self._conn, run)
        self.rowcount = self._raw.rowcount
        if kw == "INSERT" and self._raw.description is not None:
            rows = self._raw.fetchall()
            self.lastrowid = rows[0][0] if rows else None
            self._raw_consumed = True
            self._syn_rows = []
            self._syn_names = [d.name for d in self._raw.description]
        return self

    def _pragma(self, head: str):
        m = _PRAGMA_TABLE_INFO.match(head.rstrip(";"))
        if m:
            table = _strip_ident(m.group(1))
            rows = self._conn._raw.execute(
                "SELECT (c.ordinal_position - 1) AS cid, c.column_name AS name, c.data_type AS type, "
                "(CASE WHEN c.is_nullable = 'NO' THEN 1 ELSE 0 END) AS notnull, "
                "c.column_default AS dflt_value, COALESCE(k.pos, 0) AS pk "
                "FROM information_schema.columns c LEFT JOIN ("
                "  SELECT kcu.column_name, kcu.ordinal_position AS pos FROM information_schema.table_constraints tc "
                "  JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
                "  AND tc.table_schema = kcu.table_schema "
                "  WHERE tc.table_schema = 'public' AND tc.table_name = %s AND tc.constraint_type = 'PRIMARY KEY'"
                ") k ON k.column_name = c.column_name "
                "WHERE c.table_schema = 'public' AND c.table_name = %s ORDER BY c.ordinal_position",
                (table, table),
            ).fetchall()
            self._syn_rows = [tuple(r) for r in rows]
            self._syn_names = ["cid", "name", "type", "notnull", "dflt_value", "pk"]
        elif re.match(r"^\s*PRAGMA\s+integrity_check", head, re.I):
            self._syn_rows = [("ok",)]
            self._syn_names = ["integrity_check"]
        else:
            self._syn_rows = []
            self._syn_names = []
        self.rowcount = -1

    # ----- fetching -----
    def _names(self):
        if self._syn_rows is not None:
            return self._syn_names
        if self._raw.description is not None:
            return [d.name for d in self._raw.description]
        return []

    def _wrap(self, row):
        if row is None:
            return None
        rf = self._conn.row_factory
        if rf is None:
            return tuple(row)
        if rf is _sqlite3.Row or rf is Row:
            return PgRow(row, self._names())
        return rf(self, tuple(row))

    def _take_one(self):
        if self._syn_rows is not None:
            return self._syn_rows.pop(0) if self._syn_rows else None
        return self._raw.fetchone()

    def _take_all(self):
        if self._syn_rows is not None:
            rows, self._syn_rows = self._syn_rows, []
            return rows
        return self._raw.fetchall()

    def fetchone(self):
        return self._wrap(self._take_one())

    def fetchall(self):
        return [self._wrap(r) for r in self._take_all()]

    def fetchmany(self, size: int = 1):
        out = []
        for _ in range(size):
            r = self._take_one()
            if r is None:
                break
            out.append(self._wrap(r))
        return out

    def __iter__(self):
        while True:
            r = self._take_one()
            if r is None:
                return
            yield self._wrap(r)

    @property
    def description(self):
        names = self._names()
        if not names:
            return None
        return tuple((n, None, None, None, None, None, None) for n in names)

    def close(self):
        self._raw.close()

    @property
    def connection(self):
        return self._conn


# ----- a small pool: sqlite3 code opens a connection for almost every call, which is free for a file but costs a
# TLS handshake + login per call on a remote Postgres. close() (or the object being dropped) hands the connection
# back here instead; it is rolled back first, so the next user always starts outside any transaction.
POOL_MAX_IDLE = int(os.environ.get("SGS_PG_POOL_IDLE", "6"))
POOL_PING_AFTER_S = 30.0      # idle longer than this: one "SELECT 1" before it is handed out again
POOL_MAX_IDLE_S = 300.0       # idle longer than this: closed, never reused
_pool: dict = {}               # url -> list of (raw connection, time it was returned)
_pool_lock = threading.Lock()
_pool_stats = {"new": 0, "reused": 0, "dropped": 0}


def _close_quietly(raw) -> None:
    try:
        raw.close()
    except Exception:
        pass


def _open_raw(url: str):
    import time
    now = time.monotonic()
    while True:
        with _pool_lock:
            idle = _pool.get(url)
            item = idle.pop() if idle else None
        if item is None:
            break
        raw, since = item
        if raw.closed or raw.broken or now - since > POOL_MAX_IDLE_S:
            _pool_stats["dropped"] += 1
            _close_quietly(raw)
            continue
        if now - since > POOL_PING_AFTER_S:
            try:
                raw.execute("SELECT 1")
                raw.rollback()
            except Exception:
                _pool_stats["dropped"] += 1
                _close_quietly(raw)
                continue
        _pool_stats["reused"] += 1
        return raw
    kwargs: dict[str, Any] = {"connect_timeout": 20, "application_name": "sgs_app"}
    if "sslmode=" not in url:
        kwargs["sslmode"] = "require"
    _pool_stats["new"] += 1
    return psycopg.connect(url, **kwargs)


def _release_raw(url: str, raw) -> None:
    import time
    try:
        if raw.closed or raw.broken:
            return
        if raw.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            raw.rollback()                     # sqlite3 also drops what was not committed when a connection closes
        with _pool_lock:
            idle = _pool.setdefault(url, [])
            if len(idle) < POOL_MAX_IDLE:
                idle.append((raw, time.monotonic()))
                return
    except Exception:
        pass
    _close_quietly(raw)


def pool_status() -> dict:
    with _pool_lock:
        return {**_pool_stats, "idle": sum(len(v) for v in _pool.values())}


class PgConnection:
    def __init__(self, url: str):
        self._url = url
        self._raw = _open_raw(url)
        self._catalog = _Catalog(self._raw)
        self.row_factory = None
        _ensure_compat_objects(self, url)

    def cursor(self, factory=None):
        return PgCursor(self)

    def execute(self, sql: str, params: Any = None):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def executemany(self, sql: str, seq: Iterable):
        cur = self.cursor()
        cur.executemany(sql, seq)
        return cur

    def executescript(self, script: str):
        cur = self.cursor()
        cur.executescript(script)
        return cur

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        raw, self._raw = getattr(self, "_raw", None), None
        if raw is not None:
            _release_raw(self._url, raw)

    def __del__(self):
        # code written for sqlite3 often never calls close(): give the connection back when the object goes away
        try:
            self.close()
        except Exception:
            pass

    @property
    def in_transaction(self) -> bool:

        return self._raw.info.transaction_status != psycopg.pq.TransactionStatus.IDLE

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def _ensure_compat_objects(conn: PgConnection, url: str = "") -> None:
    """สร้างวิว sqlite_master ครั้งเดียวต่อฐานข้อมูลต่อโปรเซส เพื่อให้คำสั่งที่อ่านรายชื่อตารางทำงานได้"""
    if url in _setup_done:
        return
    with _setup_lock:
        if url in _setup_done:
            return
        conn._raw.execute(
            "CREATE OR REPLACE VIEW public.sqlite_master AS "
            "SELECT 'table'::text AS type, table_name::text AS name, table_name::text AS tbl_name, "
            "NULL::bigint AS rootpage, NULL::text AS sql "
            "FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
        )
        conn._raw.commit()
        _setup_done.add(url)


def _is_live_db(path: str) -> bool:
    if path == "school_archive.db":
        return True
    return os.path.abspath(path) == _LIVE_DB_ABS


def connect(database: Any, *args, **kwargs):
    """ถ้าเป็น URL ของ Postgres หรือเป็นไฟล์ฐานข้อมูลหลักและตั้ง SGS_DATABASE_URL -> Postgres
    นอกนั้นเปิด SQLite จริง"""
    text = str(database)
    if text.startswith(("postgresql://", "postgres://")):
        return PgConnection(text)
    url = os.environ.get(_ENV_URL, "").strip()
    if url and _is_live_db(text):
        return PgConnection(url)
    url2 = os.environ.get("SGS_DATABASE_URL_2", "").strip()      # tests that build a second "new machine" database
    if url2 and os.path.basename(text) == "new_machine.db":
        return PgConnection(url2)
    return _sqlite3.connect(database, *args, **kwargs)


# ----- backup / restore between Postgres and a SQLite file (the backup features still produce SQLite files) -----

_SQLITE_TYPE = {"bigint": "INTEGER", "integer": "INTEGER", "double precision": "REAL", "real": "REAL", "bytea": "BLOB"}


def _sqlite_type(pg_type: str) -> str:
    return _SQLITE_TYPE.get(pg_type, "TEXT")


def _pg_public_tables(raw) -> list:
    return [r[0] for r in raw.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name").fetchall()]


def _pg_table_columns(raw, table: str) -> list:
    return [(r[0], r[1]) for r in raw.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position", (table,)).fetchall()]


def _pg_backup_to_sqlite(conn: "PgConnection", target) -> None:
    """คัดลอกทุกตารางของ Postgres ไปเป็นไฟล์ SQLite (ข้อมูลอย่างเดียว) เพื่อใช้เป็นไฟล์สำรอง"""
    raw = conn._raw
    for table in _pg_public_tables(raw):
        cols = _pg_table_columns(raw, table)
        target.execute(f"DROP TABLE IF EXISTS {qi(table)}")
        target.execute(f"CREATE TABLE {qi(table)} (" + ", ".join(f"{qi(c)} {_sqlite_type(t)}" for c, t in cols) + ")")
        names = ", ".join(qi(c) for c, _ in cols)
        rows = raw.execute(f"SELECT {names} FROM public.{qi(table)}").fetchall()
        if rows:
            marks = ", ".join(["?"] * len(cols))
            target.executemany(f"INSERT INTO {qi(table)} ({names}) VALUES ({marks})", rows)
    target.commit()


PgConnection.backup = lambda self, target, *args, **kwargs: _pg_backup_to_sqlite(self, target)


def copy_from_sqlite(src, dst: "PgConnection") -> None:
    """ใส่ข้อมูลจากไฟล์ SQLite กลับเข้า Postgres (กู้คืน): ล้างตารางเดิมแล้วคัดลอกเฉพาะคอลัมน์ที่ตรงกัน"""
    raw = dst._raw
    pg_tables = set(_pg_public_tables(raw))
    src_tables = [r[0] for r in src.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    for table in src_tables:
        if table not in pg_tables:
            continue
        pg_cols = [c for c, _ in _pg_table_columns(raw, table)]
        src_cols = [r[1] for r in src.execute(f"PRAGMA table_info({qi(table)})").fetchall()]
        cols = [c for c in src_cols if c in pg_cols]
        if not cols:
            continue
        names = ", ".join(qi(c) for c in cols)
        raw.execute(f"DELETE FROM public.{qi(table)}")
        rows = src.execute(f"SELECT {names} FROM {qi(table)}").fetchall()
        with raw.cursor().copy(f"COPY public.{qi(table)} ({names}) FROM STDIN") as cp:
            for row in rows:
                cp.write_row(row)
        ident = dst._catalog.identity_pk(table)
        if ident and ident in cols:
            raw.execute(
                f"SELECT setval(pg_get_serial_sequence(%s, %s), COALESCE(MAX({qi(ident)}), 1), MAX({qi(ident)}) IS NOT NULL) "
                f"FROM public.{qi(table)}", (f"public.{qi(table)}", ident))


def backup_into(src, dst) -> None:
    """แทน Connection.backup() ของ sqlite3: ใช้ได้ทั้งทิศทาง SQLite->SQLite, Postgres->ไฟล์ และไฟล์->Postgres"""
    if isinstance(dst, PgConnection):
        copy_from_sqlite(src, dst)
        dst.commit()
    else:
        src.backup(dst)
