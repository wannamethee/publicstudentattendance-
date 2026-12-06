r"""ย้ายข้อมูลจาก school_archive.db (SQLite) ขึ้นฐานข้อมูล Postgres บน Supabase

ขั้นตอน
1. คัดลอกไฟล์ SQLite ด้วย backup API ของ SQLite ไฟล์ที่ระบบใช้งานอยู่ไม่ถูกแตะ สำเนานี้เก็บไว้เป็นข้อมูลก่อนย้าย
2. สร้างตารางปลายทางจาก PRAGMA: ชนิดข้อมูล, PRIMARY KEY, NOT NULL, UNIQUE และค่าเริ่มต้นแบบค่าคงที่
   ชนิดข้อมูลเปลี่ยนเป็น text ถ้าคอลัมน์มีค่าปนชนิด (จะมีหมายเหตุในรายงาน)
3. คัดลอกข้อมูลด้วย COPY ทั้งหมดในธุรกรรมเดียว
4. ตรวจในธุรกรรมเดียวกันก่อน commit: จำนวนแถวและ SHA-256 ของแต่ละตาราง (ไม่สนลำดับแถว)
   ถ้าไม่ตรงจะ rollback ทั้งหมด ฐานข้อมูลปลายทางไม่เปลี่ยน

ยังไม่ย้ายในขั้นนี้
- FOREIGN KEY, CHECK และค่าเริ่มต้นแบบนิพจน์ (เช่น CURRENT_TIMESTAMP)
- การแก้ไวยากรณ์ SQLite ในโค้ดแอป (ทำในขั้นเปลี่ยนชั้นฐานข้อมูล)

คำสั่ง
    python deploy/migrate_sqlite_to_postgres.py --dry-run          วิเคราะห์อย่างเดียว ไม่เขียนปลายทาง
    python deploy/migrate_sqlite_to_postgres.py                    ย้ายจริง ใช้ SUPABASE_DB_URL จาก supabase_backup.env
    python deploy/migrate_sqlite_to_postgres.py --target-url URL   ระบุปลายทางเอง
    --replace   ลบตารางปลายทางที่ชื่อซ้ำก่อน ใช้เฉพาะฐานทดสอบ

รหัสออก: 0 สำเร็จ | 1 ล้มเหลว | 2 ตั้งค่าไม่ครบ | 4 ตรวจไม่ตรง (rollback แล้ว)
สำเนาก่อนย้ายและรายงาน JSON อยู่ในโฟลเดอร์ backups/migration (ไม่ถูก commit)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote, urlsplit

APP_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = APP_DIR / "supabase_backup.env"
DEFAULT_SQLITE = APP_DIR / "school_archive.db"
REPORT_DIR = APP_DIR / "backups" / "migration"
EXIT_OK, EXIT_FAILED, EXIT_CONFIG, EXIT_MISMATCH = 0, 1, 2, 4
_SECRETS: list[str] = []


class ConfigError(Exception):
    """ตั้งค่าไม่ครบหรือปลายทางใช้ไม่ได้"""


def _mask(text: str) -> str:
    text = re.sub(r"(postgres(?:ql)?://[^:/@\s]+:)[^@\s]*@", r"\1****@", text)
    for secret in _SECRETS:
        if secret:
            text = text.replace(secret, "****")
    return text


def _say(msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {_mask(msg)}", flush=True)


def _env_value(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    if ENV_FILE.exists():
        for raw in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def qi(name: str) -> str:
    """ใส่เครื่องหมายคำพูดให้ชื่อตาราง/คอลัมน์ (escape " ภายในชื่อ)"""
    return '"' + name.replace('"', '""') + '"'


def snapshot(sqlite_path: Path, dest: Path) -> None:
    src = sqlite3.connect(f"file:{sqlite_path.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def declared_kind(decl: str) -> str:
    d = (decl or "").upper()
    if "BLOB" in d:
        return "bytea"
    if "INT" in d:
        return "bigint"
    if any(k in d for k in ("CHAR", "CLOB", "TEXT")):
        return "text"
    if any(k in d for k in ("REAL", "FLOA", "DOUB")):
        return "double precision"
    return "text"


def literal_default(dflt: str, kind: str) -> Optional[str]:
    s = dflt.strip()
    if s.upper() == "NULL":
        return "NULL"
    if re.fullmatch(r"-?\d+", s):
        if kind == "bigint" or kind == "double precision":
            return s
        if kind == "text":
            return "'" + s + "'"
        return None
    if re.fullmatch(r"-?\d+\.\d+", s) and kind == "double precision":
        return s
    if re.fullmatch(r"'(?:[^']|'')*'", s) and kind == "text":
        return s
    return None


def converter(kind: str) -> Callable:
    if kind == "bigint":
        return lambda v: v
    if kind == "double precision":
        return lambda v: None if v is None else float(v)
    if kind == "bytea":
        def to_bytes(v):
            if v is None:
                return None
            if isinstance(v, (bytes, bytearray, memoryview)):
                return bytes(v)
            return str(v).encode("utf-8")
        return to_bytes
    return lambda v: None if v is None else str(v)


def analyse(conn: sqlite3.Connection) -> list[dict]:
    plans: list[dict] = []
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for t in names:
        info = conn.execute(f"PRAGMA table_info({qi(t)})").fetchall()
        if not info:
            continue
        notes: list[str] = []
        pk_cols = [c[1] for c in sorted((c for c in info if c[5] > 0), key=lambda c: c[5])]
        uniques: list[list[str]] = []
        for idx in conn.execute(f"PRAGMA index_list({qi(t)})").fetchall():
            if idx[3] == "u":
                uniques.append([r[2] for r in conn.execute(f"PRAGMA index_info({qi(idx[1])})").fetchall()])
        fks = conn.execute(f"PRAGMA foreign_key_list({qi(t)})").fetchall()
        if fks:
            notes.append(f"ไม่ย้าย FOREIGN KEY {len(fks)} รายการ")

        columns: list[dict] = []
        for cid, name, decl, notnull, dflt, pkidx in info:
            kind = declared_kind(decl)
            types = {r[0] for r in conn.execute(
                f"SELECT DISTINCT typeof({qi(name)}) FROM {qi(t)}")} - {"null"}
            if "blob" in types:
                if kind != "bytea":
                    notes.append(f"{name}: มีค่า BLOB -> bytea")
                kind = "bytea"
            elif kind == "bigint" and not types <= {"integer"}:
                notes.append(f"{name}: ประกาศเป็นจำนวนเต็มแต่มีค่าชนิดอื่นปน -> text")
                kind = "text"
            elif kind == "double precision" and not types <= {"real", "integer"}:
                notes.append(f"{name}: ประกาศเป็นทศนิยมแต่มีค่าชนิดอื่นปน -> text")
                kind = "text"
            columns.append({"name": name, "kind": kind, "notnull": bool(notnull),
                            "dflt": dflt, "pk": pkidx > 0, "decl": (decl or "").upper()})

        identity = None
        if len(pk_cols) == 1:
            pkc = next(c for c in columns if c["name"] == pk_cols[0])
            if pkc["kind"] == "bigint" and pkc["decl"] == "INTEGER":
                identity = pkc["name"]

        col_defs: list[str] = []
        for c in columns:
            parts = [qi(c["name"]), c["kind"]]
            if c["name"] == identity:
                parts.append("GENERATED BY DEFAULT AS IDENTITY")
            elif c["dflt"] is not None:
                lit = literal_default(c["dflt"], c["kind"])
                if lit is None:
                    notes.append(f"{c['name']}: ค่าเริ่มต้น {c['dflt']} ไม่ย้าย")
                else:
                    parts.append("DEFAULT " + lit)
            if c["notnull"] or c["pk"] or c["name"] == identity:
                parts.append("NOT NULL")
            col_defs.append(" ".join(parts))
        constraints: list[str] = []
        if pk_cols:
            constraints.append("PRIMARY KEY (" + ", ".join(qi(c) for c in pk_cols) + ")")
        for u in uniques:
            constraints.append("UNIQUE (" + ", ".join(qi(c) for c in u) + ")")
        ddl = f"CREATE TABLE public.{qi(t)} (\n  " + ",\n  ".join(col_defs + constraints) + "\n)"

        plans.append({
            "table": t,
            "names": [c["name"] for c in columns],
            "kinds": [c["kind"] for c in columns],
            "convs": [converter(c["kind"]) for c in columns],
            "pk": pk_cols,
            "identity": identity,
            "ddl": ddl,
            "notes": notes,
        })
    return plans


def source_rows(conn: sqlite3.Connection, plan: dict):
    cols = ", ".join(qi(n) for n in plan["names"])
    convs = plan["convs"]
    for row in conn.execute(f"SELECT {cols} FROM {qi(plan['table'])}"):
        yield tuple(f(v) for f, v in zip(convs, row))


def canon(v) -> str:
    if v is None:
        return "\x00"
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "b" + bytes(v).hex()
    if isinstance(v, bool):
        return "i" + str(int(v))
    if isinstance(v, int):
        return "i" + str(v)
    if isinstance(v, float):
        return "f" + repr(v)
    return "s" + str(v)


def digest(rows) -> tuple[int, str]:
    lines = sorted("\x1f".join(canon(v) for v in row) for row in rows)
    h = hashlib.sha256()
    for line in lines:
        h.update(line.encode("utf-8", "surrogatepass"))
        h.update(b"\x1e")
    return len(lines), h.hexdigest()


def connect_target(url: str):
    try:
        import psycopg
    except ImportError as exc:
        raise ConfigError('ยังไม่ได้ติดตั้ง psycopg: python -m pip install "psycopg[binary]"') from exc
    kwargs = {"connect_timeout": 20, "application_name": "sgs_migrate"}
    if "sslmode=" not in url:
        kwargs["sslmode"] = "require"
    return psycopg.connect(url, **kwargs)


def migrate(url: str, src: sqlite3.Connection, plans: list[dict],
            src_digests: dict, replace: bool, report: dict) -> int:
    with connect_target(url) as conn:
        cur = conn.cursor()
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        existing = {r[0] for r in cur.fetchall()}
        wanted = {p["table"] for p in plans}
        clash = sorted(existing & wanted)
        if clash and not replace:
            raise ConfigError("ปลายทางมีตารางชื่อเดียวกันแล้ว: " + ", ".join(clash)
                              + " (ถ้าเป็นฐานทดสอบ ใช้ --replace)")
        for t in clash:
            cur.execute(f"DROP TABLE public.{qi(t)} CASCADE")
            _say(f"ลบตารางเดิม {t}")

        for p in plans:
            cur.execute(p["ddl"])
        _say(f"สร้าง {len(plans)} ตารางแล้ว กำลังคัดลอกข้อมูล")

        for p in plans:
            cols_sql = ", ".join(qi(n) for n in p["names"])
            with cur.copy(f"COPY public.{qi(p['table'])} ({cols_sql}) FROM STDIN") as cp:
                for row in source_rows(src, p):
                    cp.write_row(row)
            if p["identity"]:
                cur.execute(
                    "SELECT setval(pg_get_serial_sequence(%s, %s), "
                    f"COALESCE(MAX({qi(p['identity'])}), 1), MAX({qi(p['identity'])}) IS NOT NULL) "
                    f"FROM public.{qi(p['table'])}",
                    (f"public.{qi(p['table'])}", p["identity"]),
                )

        mismatches: list[str] = []
        results: list[dict] = []
        for p in plans:
            cols_sql = ", ".join(qi(n) for n in p["names"])
            cur.execute(f"SELECT {cols_sql} FROM public.{qi(p['table'])}")
            got = digest(cur.fetchall())
            exp = src_digests[p["table"]]
            ok = got == exp
            if not ok:
                mismatches.append(p["table"])
            results.append({"table": p["table"], "rows_source": exp[0], "rows_target": got[0],
                            "sha256_match": ok, "notes": p["notes"]})
        report["tables"] = results

        if mismatches:
            conn.rollback()
            report["result"] = "rolled_back_mismatch"
            _say("ตรวจไม่ตรง: " + ", ".join(mismatches) + " -> rollback ไม่มีการเปลี่ยนที่ปลายทาง")
            return EXIT_MISMATCH
        conn.commit()
        report["result"] = "committed"
        return EXIT_OK


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="ย้าย school_archive.db ขึ้น Postgres (Supabase)")
    ap.add_argument("--sqlite", default=str(DEFAULT_SQLITE), help="ไฟล์ SQLite ต้นทาง")
    ap.add_argument("--target-url", default="", help="URL ปลายทาง (ค่าเริ่มต้นอ่านจาก supabase_backup.env)")
    ap.add_argument("--dry-run", action="store_true", help="วิเคราะห์อย่างเดียว ไม่เขียนปลายทาง")
    ap.add_argument("--replace", action="store_true", help="ลบตารางปลายทางที่ชื่อซ้ำก่อน (ฐานทดสอบเท่านั้น)")
    args = ap.parse_args(argv)

    src_path = Path(args.sqlite)
    if not src_path.exists():
        _say(f"ไม่พบไฟล์ต้นทาง {src_path}")
        return EXIT_CONFIG

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    snap_path = REPORT_DIR / f"pre_migration_{stamp}.db"
    _say(f"คัดลอกไฟล์ต้นทางเป็นสำเนาก่อนย้าย: {snap_path.name}")
    snapshot(src_path, snap_path)
    report: dict = {"started": datetime.now().isoformat(timespec="seconds"),
                    "source": str(src_path), "snapshot": snap_path.name,
                    "mode": "dry-run" if args.dry_run else "migrate"}

    src = sqlite3.connect(snap_path)
    rc = EXIT_OK
    try:
        plans = analyse(src)
        src_digests = {}
        total = 0
        for p in plans:
            src_digests[p["table"]] = digest(source_rows(src, p))
            total += src_digests[p["table"]][0]
            note = f"  หมายเหตุ {len(p['notes'])}" if p["notes"] else ""
            _say(f"{p['table']:<34} {src_digests[p['table']][0]:>7} แถว  {len(p['names']):>3} คอลัมน์{note}")
            for n in p["notes"]:
                _say(f"    - {n}")
        _say(f"รวม {len(plans)} ตาราง {total} แถว")

        if args.dry_run:
            report["result"] = "dry-run"
            report["tables"] = [{"table": p["table"], "rows_source": src_digests[p["table"]][0],
                                 "notes": p["notes"]} for p in plans]
            return EXIT_OK

        url = args.target_url or _env_value("SUPABASE_DB_URL")
        if not url:
            raise ConfigError("ยังไม่มี SUPABASE_DB_URL (ตั้งใน supabase_backup.env หรือใช้ --target-url)")
        if not re.match(r"^postgres(ql)?://", url):
            raise ConfigError("ปลายทางต้องขึ้นต้นด้วย postgresql://")
        if re.search(r":6543(/|$|\?)", url):
            raise ConfigError("ใช้พอร์ต 5432 (Session pooler) ไม่ใช่ 6543")
        password = urlsplit(url).password or ""
        _SECRETS.extend([password, unquote(password)])

        _say("เริ่มย้ายข้อมูลไปยัง " + (urlsplit(url).hostname or "ปลายทาง"))
        rc = migrate(url, src, plans, src_digests, args.replace, report)
        if rc == EXIT_OK:
            _say("สำเร็จ: ทุกตารางตรงกันทั้งจำนวนแถวและ SHA-256")
        return rc
    except ConfigError as exc:
        _say(f"ตั้งค่าไม่ครบ: {exc}")
        report["result"] = "config_error"
        return EXIT_CONFIG
    except Exception as exc:
        _say(f"ล้มเหลว {type(exc).__name__}: {exc} (rollback แล้ว ปลายทางไม่เปลี่ยน)")
        report["result"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
        return EXIT_FAILED
    finally:
        src.close()
        report["finished"] = datetime.now().isoformat(timespec="seconds")
        report_path = REPORT_DIR / f"migration_{stamp}.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        _say(f"รายงาน: {report_path.name}")


if __name__ == "__main__":
    sys.exit(main())
