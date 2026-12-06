r"""สำรองข้อมูลจากฐานข้อมูล Supabase (PostgreSQL) มาเก็บที่เครื่องโรงเรียนทุกคืน

ทำอะไร
- อ่านทุกตารางใน schema public ในธุรกรรมอ่านอย่างเดียวชุดเดียว (REPEATABLE READ) จึงได้ข้อมูลชุดเดียวกันทั้งหมด
- เขียนแต่ละตารางเป็น CSV (UTF-8) พร้อม manifest.json เก็บจำนวนแถว ขนาด SHA-256 และชื่อคอลัมน์
- บีบเป็น supabase_<วันเวลา>.zip แล้วเปิดตรวจซ้ำ (SHA-256 และจำนวนแถว) ก่อนถือว่าสำเร็จ
- ลบชุดที่เก่ากว่า KEEP_DAYS วัน เฉพาะหลังชุดใหม่ผ่านการตรวจแล้ว
- ไม่อัปโหลดขึ้นคลาวด์ ไฟล์สำรองอยู่ในเครื่องนี้เท่านั้น

ข้อจำกัด: ไม่ใช่ pg_dump จึงไม่มี index, constraint, function และ schema auth/storage ของ Supabase
ตอนกู้คืนต้องสร้างตารางตามโค้ดของระบบก่อน แล้วค่อยนำเข้า CSV (ชื่อคอลัมน์และชนิดอยู่ใน manifest.json)

ตั้งค่าในไฟล์ supabase_backup.env ที่โฟลเดอร์หลักของโปรแกรม (ไม่ถูก commit ลง git)
    SUPABASE_DB_URL=postgresql://...   ใช้ Session pooler พอร์ต 5432 (รองรับ IPv4)
    KEEP_DAYS=7                        ไม่บังคับ ค่าเริ่มต้น 7
    BACKUP_DIR=...                     ไม่บังคับ ค่าเริ่มต้น backups\supabase

คำสั่ง
    python deploy/supabase_backup.py                 สำรองหนึ่งครั้ง
    python deploy/supabase_backup.py --check         ทดสอบการเชื่อมต่อและนับแถว ไม่สร้างไฟล์สำรอง
    python deploy/supabase_backup.py --verify ไฟล์.zip   ตรวจไฟล์สำรองที่มีอยู่

รหัสออก: 0 สำเร็จ | 1 ล้มเหลว | 2 ตั้งค่าไม่ครบ | 3 ข้ามเพราะยังมีการสำรองอื่นทำงานอยู่
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlsplit

csv.field_size_limit(2**31 - 1)

APP_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = APP_DIR / "supabase_backup.env"
DEFAULT_BACKUP_DIR = APP_DIR / "backups" / "supabase"
FORMAT = "sgs-supabase-backup"
FORMAT_VERSION = 1
ZIP_PREFIX = "supabase_"
LOCK_STALE_SECONDS = 2 * 60 * 60
EXIT_OK, EXIT_FAILED, EXIT_CONFIG, EXIT_BUSY = 0, 1, 2, 3
_SECRETS: list[str] = []


class ConfigError(Exception):
    """ตั้งค่าไม่ครบหรือผิดรูปแบบ"""


class BackupError(Exception):
    """การสำรองหรือการตรวจไฟล์สำรองไม่ผ่าน"""


@dataclass
class Settings:
    url: str
    backup_dir: Path
    keep_days: int

    @property
    def log_file(self) -> Path:
        return self.backup_dir / "backup.log"

    @property
    def lock_file(self) -> Path:
        return self.backup_dir / ".running"

    @property
    def failed_marker(self) -> Path:
        return self.backup_dir / "LAST_FAILED.txt"


def _mask(text: str) -> str:
    """ซ่อนรหัสผ่านก่อนเขียนลงจอหรือไฟล์ล็อก"""
    text = re.sub(r"(postgres(?:ql)?://[^:/@\s]+:)[^@\s]*@", r"\1****@", text)
    for secret in _SECRETS:
        if secret:
            text = text.replace(secret, "****")
    return text


def _say(msg: str, settings: Optional[Settings] = None) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {_mask(msg)}"
    print(line, flush=True)
    if settings is not None:
        try:
            settings.backup_dir.mkdir(parents=True, exist_ok=True)
            with open(settings.log_file, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def _hint(msg: str) -> str:
    low = msg.lower()
    if "tenant" in low or "paused" in low or "not found" in low:
        return " (ตรวจว่าโปรเจกต์ Supabase ไม่ได้ถูกพัก และ URL ถูกต้อง)"
    if "timeout" in low or "could not connect" in low or "connection refused" in low or "getaddrinfo" in low:
        return " (เชื่อมต่อไม่ได้: ตรวจอินเทอร์เน็ตของเครื่อง และใช้ Session pooler พอร์ต 5432)"
    if "password" in low or "authentication" in low:
        return " (รหัสผ่านไม่ถูกต้อง ตรวจใน supabase_backup.env)"
    return ""


def _read_env_file(path: Path) -> dict:
    values: dict = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_settings() -> Settings:
    file_values = _read_env_file(ENV_FILE)

    def pick(name: str, default: str = "") -> str:
        return os.environ.get(name) or file_values.get(name) or default

    url = pick("SUPABASE_DB_URL")
    if not url:
        raise ConfigError(f"ยังไม่มี SUPABASE_DB_URL ใน {ENV_FILE} (ดูตัวอย่างใน supabase_backup.env.example)")
    if not re.match(r"^postgres(ql)?://", url):
        raise ConfigError("SUPABASE_DB_URL ต้องขึ้นต้นด้วย postgresql://")
    try:
        parts = urlsplit(url)
        _ = (parts.hostname, parts.port, parts.password)
    except ValueError as exc:
        raise ConfigError(
            "SUPABASE_DB_URL อ่านไม่ได้ อาจมีอักขระพิเศษในรหัสผ่าน เช่น [ ] หรืออักษรไทย "
            "ให้ใช้รหัสตัวอักษรอังกฤษและตัวเลข หรือแปลงอักขระพิเศษเป็น %XX"
        ) from exc
    if re.search(r":6543(/|$|\?)", url):
        raise ConfigError("ใช้พอร์ต 5432 (Session pooler) ไม่ใช่ 6543 (Transaction pooler)")
    try:
        keep_days = int(pick("KEEP_DAYS", "7"))
    except ValueError as exc:
        raise ConfigError("KEEP_DAYS ต้องเป็นจำนวนเต็ม") from exc
    if keep_days < 1:
        raise ConfigError("KEEP_DAYS ต้องอย่างน้อย 1")
    backup_dir = Path(pick("BACKUP_DIR", str(DEFAULT_BACKUP_DIR)))
    return Settings(url=url, backup_dir=backup_dir, keep_days=keep_days)


def _psycopg():
    try:
        import psycopg
    except ImportError as exc:
        raise ConfigError('ยังไม่ได้ติดตั้ง psycopg: รัน pip install "psycopg[binary]"') from exc
    return psycopg


def _connect(url: str):
    psycopg = _psycopg()
    kwargs = {"connect_timeout": 20, "application_name": "sgs_backup"}
    if "sslmode=" not in url:
        kwargs["sslmode"] = "require"
    return psycopg.connect(url, **kwargs)


def _read_tables(url: str, out_dir: Optional[Path]) -> list[dict]:
    """อ่านทุกตารางใน public ในธุรกรรมเดียว ถ้า out_dir ระบุ จะเขียน CSV ด้วย"""
    _psycopg()
    from psycopg import IsolationLevel, sql

    tables: list[dict] = []
    with _connect(url) as conn:
        conn.read_only = True
        conn.isolation_level = IsolationLevel.REPEATABLE_READ
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                "ORDER BY table_name"
            )
            names = [row[0] for row in cur.fetchall()]
            for index, name in enumerate(names, start=1):
                ident = sql.Identifier(name)
                cur.execute(sql.SQL("SELECT count(*) FROM public.{}").format(ident))
                rows = cur.fetchone()[0]
                cur.execute(
                    "SELECT column_name, data_type, is_nullable, column_default "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = %s "
                    "ORDER BY ordinal_position",
                    (name,),
                )
                columns = [
                    {"name": c, "type": t, "nullable": n == "YES", "default": d}
                    for c, t, n, d in cur.fetchall()
                ]
                entry = {"name": name, "rows": rows, "columns": columns, "file": None}
                if out_dir is not None:
                    rel = f"tables/t{index:03d}.csv"
                    (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                    query = sql.SQL(
                        "COPY (SELECT * FROM public.{}) TO STDOUT WITH (FORMAT CSV, HEADER true)"
                    ).format(ident)
                    with open(out_dir / rel, "wb") as fh, cur.copy(query) as copy:
                        for chunk in copy:
                            fh.write(chunk)
                    entry["file"] = rel
                tables.append(entry)
    return tables


def check_connection(settings: Settings) -> int:
    tables = _read_tables(settings.url, None)
    for t in tables:
        print(f"  {t['name']:<34} {t['rows']:>8} แถว   {len(t['columns']):>3} คอลัมน์")
    total = sum(t["rows"] for t in tables)
    _say(
        f"เชื่อมต่อได้ {urlsplit(settings.url).hostname} พบ {len(tables)} ตาราง รวม {total} แถว "
        "(ไม่ได้สร้างไฟล์สำรอง)"
    )
    return EXIT_OK


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _csv_records(stream) -> int:
    """นับจำนวนระเบียน CSV (ไม่นับหัวตาราง) รองรับข้อความที่มีขึ้นบรรทัดใหม่ในช่อง"""
    text = io.TextIOWrapper(stream, encoding="utf-8", newline="")
    reader = csv.reader(text)
    if next(reader, None) is None:
        text.detach()
        return 0
    count = sum(1 for _ in reader)
    text.detach()
    return count


def _write_manifest(tables: list[dict], folder: Path) -> dict:
    entries = []
    total = 0
    for t in tables:
        path = folder / t["file"]
        with open(path, "rb") as fh:
            records = _csv_records(fh)
        if records != t["rows"]:
            raise BackupError(f"{t['name']}: ไฟล์มี {records} แถว แต่ฐานข้อมูลนับได้ {t['rows']}")
        entries.append(
            {
                "name": t["name"],
                "file": t["file"],
                "rows": t["rows"],
                "bytes": path.stat().st_size,
                "sha256": _sha256_file(path),
                "columns": t["columns"],
            }
        )
        total += t["rows"]
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "table_count": len(entries),
        "total_rows": total,
        "tables": entries,
        "note": "สำรองเฉพาะตารางใน schema public เป็น CSV ไม่มี index, constraint, function และ schema auth/storage ของ Supabase",
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _zip_folder(folder: Path, zip_path: Path, tables: list[dict]) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(folder / "manifest.json", "manifest.json")
        for t in tables:
            zf.write(folder / t["file"], t["file"])


def verify_zip(zip_path: Path) -> dict:
    """ตรวจไฟล์สำรอง: zip ไม่เสีย, SHA-256 ของทุกตารางตรง, จำนวนแถวตรง"""
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise BackupError(f"ไฟล์ zip เสียที่ {bad}")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        if manifest.get("format") != FORMAT:
            raise BackupError("ไม่ใช่ไฟล์สำรองของโปรแกรมนี้")
        names = set(zf.namelist())
        total = 0
        for t in manifest["tables"]:
            if t["file"] not in names:
                raise BackupError(f"ไม่พบ {t['file']} ในไฟล์สำรอง")
            data = zf.read(t["file"])
            if hashlib.sha256(data).hexdigest() != t["sha256"]:
                raise BackupError(f"{t['name']}: SHA-256 ไม่ตรง ไฟล์อาจเสียหาย")
            records = _csv_records(io.BytesIO(data))
            if records != t["rows"]:
                raise BackupError(f"{t['name']}: มี {records} แถว ควรมี {t['rows']}")
            total += t["rows"]
        if total != manifest.get("total_rows"):
            raise BackupError("ยอดรวมแถวใน manifest ไม่ตรง")
    return {"tables": len(manifest["tables"]), "rows": total, "created_at": manifest.get("created_at")}


def _stamp_of(name: str) -> Optional[datetime]:
    m = re.fullmatch(r"supabase_(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})\.zip", name)
    if not m:
        return None
    return datetime.strptime(f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}", "%Y-%m-%d %H:%M:%S")


def _prune(settings: Settings, keep: str) -> int:
    cutoff = datetime.now() - timedelta(days=settings.keep_days)
    removed = 0
    for path in settings.backup_dir.glob(f"{ZIP_PREFIX}*.zip"):
        if path.name == keep:
            continue
        when = _stamp_of(path.name)
        if when is not None and when < cutoff:
            path.unlink()
            removed += 1
    return removed


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists():
        path.unlink()


def run_backup(settings: Settings) -> int:
    root = settings.backup_dir
    root.mkdir(parents=True, exist_ok=True)
    if settings.lock_file.exists():
        age = time.time() - settings.lock_file.stat().st_mtime
        if age < LOCK_STALE_SECONDS:
            _say("ข้าม: ยังมีการสำรองอื่นทำงานอยู่ (ถ้าแน่ใจว่าไม่มี ให้ลบไฟล์ .running)", settings)
            return EXIT_BUSY
        _say("พบไฟล์ .running เก่าเกิน 2 ชั่วโมง ลบแล้วทำต่อ", settings)
    settings.lock_file.write_text(str(os.getpid()), encoding="utf-8")

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    partial = root / f"_partial_{stamp}"
    partial_zip = root / f"_partial_{stamp}.zip"
    started = time.time()
    try:
        _say(f"เริ่มสำรองจาก {urlsplit(settings.url).hostname}", settings)
        _remove(partial)
        partial.mkdir(parents=True)
        tables = _read_tables(settings.url, partial)
        if not tables:
            raise BackupError("ไม่พบตารางใน schema public (ยังไม่ได้ย้ายข้อมูลขึ้น Supabase หรือ URL ไม่ถูกต้อง)")
        _write_manifest(tables, partial)
        _zip_folder(partial, partial_zip, tables)
        info = verify_zip(partial_zip)

        final = root / f"{ZIP_PREFIX}{stamp}.zip"
        os.replace(partial_zip, final)
        _remove(partial)
        removed = _prune(settings, keep=final.name)
        settings.failed_marker.unlink(missing_ok=True)
        size_mb = final.stat().st_size / (1024 * 1024)
        _say(
            f"สำเร็จ {final.name}: {info['tables']} ตาราง {info['rows']} แถว {size_mb:.2f} MB "
            f"ใช้เวลา {time.time() - started:.0f} วินาที ลบชุดเก่า {removed} ชุด",
            settings,
        )
        return EXIT_OK
    except Exception as exc:
        _remove(partial)
        _remove(partial_zip)
        if isinstance(exc, ConfigError):
            raise
        msg = f"{type(exc).__name__}: {exc}"
        settings.failed_marker.write_text(
            f"{datetime.now():%Y-%m-%d %H:%M:%S}\n{_mask(msg)}{_hint(msg)}\n", encoding="utf-8"
        )
        _say("ล้มเหลว " + msg + _hint(msg), settings)
        return EXIT_FAILED
    finally:
        settings.lock_file.unlink(missing_ok=True)


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="สำรองฐานข้อมูล Supabase มาเก็บที่เครื่องโรงเรียน")
    parser.add_argument("--check", action="store_true", help="ทดสอบการเชื่อมต่อและนับแถว ไม่สร้างไฟล์สำรอง")
    parser.add_argument("--verify", metavar="ไฟล์.zip", help="ตรวจไฟล์สำรองที่มีอยู่ (SHA-256 และจำนวนแถว)")
    args = parser.parse_args(argv)

    if args.verify:
        try:
            info = verify_zip(Path(args.verify))
        except (BackupError, OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            _say(f"ไม่ผ่าน: {exc}")
            return EXIT_FAILED
        _say(f"ผ่าน: {info['tables']} ตาราง {info['rows']} แถว ตรงกับ SHA-256 และจำนวนแถวทั้งหมด")
        return EXIT_OK

    try:
        settings = load_settings()
    except ConfigError as exc:
        _say(f"ตั้งค่าไม่ครบ: {exc}")
        return EXIT_CONFIG
    password = urlsplit(settings.url).password or ""
    _SECRETS.extend([password, unquote(password)])

    try:
        if args.check:
            return check_connection(settings)
        return run_backup(settings)
    except ConfigError as exc:
        _say(f"ตั้งค่าไม่ครบ: {exc}", settings)
        return EXIT_CONFIG
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        _say("ล้มเหลว " + msg + _hint(msg))
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
