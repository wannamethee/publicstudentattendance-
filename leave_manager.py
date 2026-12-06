import pgcompat as sqlite3
import school_profile
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime, date

FORM_LEAVE_TYPES = ("ลาป่วย", "ลากิจ", "ลาคลอด", "ลาอุปสมบท")
VALID_LEAVE_TYPES = set(FORM_LEAVE_TYPES) | {"ขอเข้าสาย"}

LEAVE_TYPE_ALIASES = {
    "ป่วย": "ลาป่วย",
    "ลาป่วย": "ลาป่วย",
    "กิจส่วนตัว": "ลากิจ",
    "ลากิจส่วนตัว": "ลากิจ",
    "ลากิจ": "ลากิจ",
    "คลอด": "ลาคลอด",
    "คลอดบุตร": "ลาคลอด",
    "ลาคลอดบุตร": "ลาคลอด",
    "ลาคลอด": "ลาคลอด",
    "อุปสมบท": "ลาอุปสมบท",
    "ลาอุปสมบท": "ลาอุปสมบท",
    "ขอเข้าสาย": "ขอเข้าสาย",
}

DEFAULT_SUBJECTS = {
    "ลาป่วย": "ขออนุญาตลาป่วย",
    "ลากิจ": "ขออนุญาตลากิจส่วนตัว",
    "ลาคลอด": "ขออนุญาตลาคลอดบุตร",
    "ลาอุปสมบท": "ขออนุญาตลาอุปสมบท",
    "ขอเข้าสาย": "ขออนุญาตเข้าปฏิบัติราชการสาย",
}

FORM_TABLE_LABELS = {
    "ลาป่วย": "ลาป่วย",
    "ลากิจ": "ลากิจส่วนตัว",
    "ลาคลอด": "ลาคลอด",
    "ลาอุปสมบท": "ลาอุปสมบท",
}

IGNORED_STATUSES = ("rejected", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS teacher_leaves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_code TEXT NOT NULL,
    teacher_name TEXT NOT NULL,
    leave_type TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT,
    expected_arrival_time TEXT,
    reason TEXT,
    contact_phone TEXT,
    written_at TEXT DEFAULT '',
    written_date TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    position TEXT DEFAULT '',
    contact_address TEXT DEFAULT '',
    last_leave_type TEXT DEFAULT '',
    last_leave_start TEXT DEFAULT '',
    last_leave_end TEXT DEFAULT '',
    last_leave_days INTEGER DEFAULT 0,
    receipt_no TEXT DEFAULT '',
    receipt_date TEXT DEFAULT '',
    receipt_time TEXT DEFAULT '',
    received_by TEXT DEFAULT '',
    reviewer_note TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',
    approved_by TEXT,
    approved_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_teacher_leaves_code ON teacher_leaves(teacher_code);
CREATE INDEX IF NOT EXISTS idx_teacher_leaves_date ON teacher_leaves(start_date);
"""

EXTRA_COLUMNS: List[Tuple[str, str]] = [
    ("written_at", "TEXT DEFAULT ''"),
    ("written_date", "TEXT DEFAULT ''"),
    ("subject", "TEXT DEFAULT ''"),
    ("position", "TEXT DEFAULT ''"),
    ("contact_address", "TEXT DEFAULT ''"),
    ("last_leave_type", "TEXT DEFAULT ''"),
    ("last_leave_start", "TEXT DEFAULT ''"),
    ("last_leave_end", "TEXT DEFAULT ''"),
    ("last_leave_days", "INTEGER DEFAULT 0"),
    ("receipt_no", "TEXT DEFAULT ''"),
    ("receipt_date", "TEXT DEFAULT ''"),
    ("receipt_time", "TEXT DEFAULT ''"),
    ("received_by", "TEXT DEFAULT ''"),
    ("reviewer_note", "TEXT DEFAULT ''"),
]


def normalize_leave_type(leave_type: str) -> str:
    raw = (leave_type or "").strip()
    return LEAVE_TYPE_ALIASES.get(raw, raw)


def get_db_connection(db_path: str = "school_archive.db"):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def migrate_leave_columns(conn: sqlite3.Connection) -> None:
    """Add new form columns one statement at a time so an open caller transaction is never auto-committed."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(teacher_leaves)").fetchall()}
    if not existing:
        return
    for col, col_def in EXTRA_COLUMNS:
        if col not in existing:
            conn.execute(f"ALTER TABLE teacher_leaves ADD COLUMN {col} {col_def}")


def ensure_leave_schema(db_path: str = "school_archive.db") -> None:
    with get_db_connection(db_path) as conn:
        for stmt in SCHEMA.split(";"):
            stmt = " ".join(ln.split("--")[0] for ln in stmt.splitlines()).strip()
            if stmt:
                conn.execute(stmt)
        migrate_leave_columns(conn)
        conn.commit()


def calc_days(start_date: str, end_date: Optional[str]) -> int:
    try:
        s = datetime.strptime(start_date.strip()[:10], "%Y-%m-%d").date()
        e = datetime.strptime(end_date.strip()[:10], "%Y-%m-%d").date() if end_date and end_date.strip() else s
        if e < s:
            return 1
        return (e - s).days + 1
    except Exception:
        return 1


def _last_leave_category(leave_type: str) -> str:
    lt = normalize_leave_type(leave_type)
    if lt == "ลาป่วย":
        return "ป่วย"
    if lt == "ลากิจ":
        return "กิจส่วนตัว"
    if lt in ("ลาคลอด", "ลาอุปสมบท"):
        return "คลอดบุตรหรือลาอุปสมบท"
    return ""


def _decorate_leave_dict(d: Dict[str, Any]) -> Dict[str, Any]:
    l_type = normalize_leave_type(d.get("leave_type", ""))
    d["leave_type"] = l_type
    d["leave_type_display"] = FORM_TABLE_LABELS.get(l_type, l_type)
    start_d = (d.get("start_date") or "").strip()[:10]
    end_d = (d.get("end_date") or "").strip()[:10] or start_d
    d["start_date"] = start_d
    d["end_date"] = end_d
    d["times_count"] = 1
    if l_type == "ขอเข้าสาย":
        d["days_count"] = 0
    else:
        d["days_count"] = calc_days(start_d, end_d)
    d["late_time"] = d.get("expected_arrival_time") or d.get("late_time") or ""
    d["phone"] = d.get("contact_phone") or d.get("phone") or ""
    d["written_at"] = d.get("written_at") or ""
    d["written_date"] = d.get("written_date") or (d.get("created_at") or "")[:10] or start_d
    d["subject"] = d.get("subject") or DEFAULT_SUBJECTS.get(l_type, "")
    d["position"] = d.get("position") or "ครู"
    d["contact_address"] = d.get("contact_address") or ""
    d["last_leave_type"] = d.get("last_leave_type") or ""
    d["last_leave_start"] = d.get("last_leave_start") or ""
    d["last_leave_end"] = d.get("last_leave_end") or ""
    d["last_leave_days"] = int(d.get("last_leave_days") or 0)
    d["receipt_no"] = d.get("receipt_no") or ""
    d["receipt_date"] = d.get("receipt_date") or ""
    d["receipt_time"] = d.get("receipt_time") or ""
    d["received_by"] = d.get("received_by") or ""
    d["reviewer_note"] = d.get("reviewer_note") or ""
    return d


def compute_leave_form_stats(
    teacher_code: str,
    current_leave_type: Optional[str] = None,
    current_days: Optional[int] = None,
    exclude_id: Optional[int] = None,
    before_sort_key: Optional[Tuple[str, int]] = None,
    db_path: str = "school_archive.db",
) -> Dict[str, Any]:
    """
    คำนวณสถิติการลาตามตารางใบลาราชการ 5 แถว x 6 ช่องตัวเลข:
    แถว: ลาป่วย, ลากิจ (ลากิจส่วนตัว), ลาคลอด, ลาอุปสมบท, รวม
    คอลัมน์: ลามาแล้ว (วัน, ครั้ง) | ลาครั้งนี้ (วัน, ครั้ง) | รวม (วัน, ครั้ง)
    พร้อมค้นหาการลาครั้งสุดท้าย (last_leave) ให้อัตโนมัติ
    """
    ensure_leave_schema(db_path)
    code = (teacher_code or "").strip()
    cur_type = normalize_leave_type(current_leave_type or "")

    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """SELECT * FROM teacher_leaves
               WHERE teacher_code = ?
                 AND COALESCE(status, 'pending') NOT IN (?, ?)
               ORDER BY start_date DESC, id DESC""",
            (code, *IGNORED_STATUSES),
        ).fetchall()

    prior_leaves: List[Dict[str, Any]] = []
    for r in rows:
        rec = _decorate_leave_dict(dict(r))
        if rec["leave_type"] not in FORM_LEAVE_TYPES:
            continue
        if exclude_id is not None and rec["id"] == exclude_id:
            continue
        if before_sort_key is not None:
            b_date, b_id = before_sort_key
            if (rec["start_date"], rec["id"]) >= (b_date, b_id):
                continue
        prior_leaves.append(rec)

    prior_stats: Dict[str, Dict[str, int]] = {
        lt: {"days": 0, "times": 0} for lt in FORM_LEAVE_TYPES
    }
    for lv in prior_leaves:
        lt = lv["leave_type"]
        prior_stats[lt]["days"] += int(lv["days_count"])
        prior_stats[lt]["times"] += 1

    prior_stats["รวม"] = {
        "days": sum(prior_stats[lt]["days"] for lt in FORM_LEAVE_TYPES),
        "times": sum(prior_stats[lt]["times"] for lt in FORM_LEAVE_TYPES),
    }

    c_days = int(current_days or 0) if cur_type in FORM_LEAVE_TYPES else 0
    table_rows: List[Dict[str, Any]] = []
    sum_prior_d = sum_prior_t = sum_this_d = sum_this_t = sum_tot_d = sum_tot_t = 0

    for lt in FORM_LEAVE_TYPES:
        pd = prior_stats[lt]["days"]
        pt = prior_stats[lt]["times"]
        td = c_days if (lt == cur_type and c_days > 0) else 0
        tt = 1 if (lt == cur_type and c_days > 0) else 0
        rd = pd + td
        rt = pt + tt
        sum_prior_d += pd
        sum_prior_t += pt
        sum_this_d += td
        sum_this_t += tt
        sum_tot_d += rd
        sum_tot_t += rt
        table_rows.append({
            "leave_type": lt,
            "label": FORM_TABLE_LABELS[lt],
            "prior_days": pd,
            "prior_times": pt,
            "this_days": td,
            "this_times": tt,
            "total_days": rd,
            "total_times": rt,
        })

    table_rows.append({
        "leave_type": "รวม",
        "label": "รวม",
        "prior_days": sum_prior_d,
        "prior_times": sum_prior_t,
        "this_days": sum_this_d,
        "this_times": sum_this_t,
        "total_days": sum_tot_d,
        "total_times": sum_tot_t,
    })

    last_leave = None
    if prior_leaves:
        latest = prior_leaves[0]
        last_leave = {
            "id": latest["id"],
            "leave_type": latest["leave_type"],
            "leave_type_display": latest["leave_type_display"],
            "category": _last_leave_category(latest["leave_type"]),
            "start_date": latest["start_date"],
            "end_date": latest["end_date"],
            "days_count": latest["days_count"],
        }

    return {
        "prior_stats": prior_stats,
        "table_rows": table_rows,
        "last_leave": last_leave,
    }


def get_leave_form_context(
    teacher_code: str,
    exclude_id: Optional[int] = None,
    db_path: str = "school_archive.db",
) -> Dict[str, Any]:
    """คืนค่าข้อมูลประจำโรงเรียน ข้อมูลผู้บังคับบัญชา ค่าเริ่มต้นของครู และสถิติลามาแล้วสำหรับเติมฟอร์มอัตโนมัติ"""
    ensure_leave_schema(db_path)
    code = (teacher_code or "").strip()

    school_full = school_profile.full_name(db_path)
    area_office = school_profile.get("school_area_office", db_path)
    director_title = school_profile.director_title(db_path) or f"ผู้อำนวยการ{school_full}"
    director_name = school_profile.DIRECTOR_NAME

    teacher_name = ""
    default_position = "ครู"
    default_address = ""
    default_phone = ""
    reviewer_name = ""
    head_code = school_profile.personnel_head_code(db_path)

    with get_db_connection(db_path) as conn:
        try:
            sig = conn.execute("SELECT * FROM school_signatories ORDER BY id DESC LIMIT 1").fetchone()
            if sig:
                if sig["school_name"]:
                    school_full = sig["school_name"]
                if sig["director_name"]:
                    director_name = sig["director_name"]
                if "director_title" in sig.keys() and sig["director_title"]:
                    director_title = sig["director_title"]
        except Exception:
            pass

        if head_code:
            hr = conn.execute("SELECT name FROM school_teachers WHERE code = ?", (head_code,)).fetchone()
            if hr and hr["name"]:
                reviewer_name = str(hr["name"]).strip()

        tr = conn.execute("SELECT name FROM school_teachers WHERE code = ?", (code,)).fetchone()
        if tr and tr["name"]:
            teacher_name = str(tr["name"]).strip()

        prev_rows = conn.execute(
            """SELECT position, contact_address, contact_phone, teacher_name
               FROM teacher_leaves
               WHERE teacher_code = ?
               ORDER BY id DESC""",
            (code,),
        ).fetchall()
        for pr in prev_rows:
            if not teacher_name and pr["teacher_name"]:
                teacher_name = str(pr["teacher_name"]).strip()
            if default_position == "ครู" and pr["position"] and str(pr["position"]).strip():
                default_position = str(pr["position"]).strip()
            if not default_address and pr["contact_address"] and str(pr["contact_address"]).strip():
                default_address = str(pr["contact_address"]).strip()
            if not default_phone and pr["contact_phone"] and str(pr["contact_phone"]).strip():
                default_phone = str(pr["contact_phone"]).strip()

        all_teachers_rows = conn.execute(
            "SELECT code, name FROM school_teachers WHERE code IS NOT NULL AND TRIM(code) != '' ORDER BY id"
        ).fetchall()

    teachers_list = []
    try:
        import database
        for r in all_teachers_rows:
            tc, tn = str(r["code"]).strip(), str(r["name"] or "").strip()
            if database.is_school_director(tc, tn, db_path):
                continue
            teachers_list.append({"teacher_code": tc, "teacher_name": tn})
    except Exception:
        teachers_list = [
            {"teacher_code": str(r["code"]).strip(), "teacher_name": str(r["name"] or "").strip()}
            for r in all_teachers_rows
        ]

    before_key = None
    if exclude_id is not None:
        with get_db_connection(db_path) as conn:
            target_row = conn.execute(
                "SELECT start_date, id FROM teacher_leaves WHERE id = ?", (exclude_id,)
            ).fetchone()
            if target_row:
                before_key = (str(target_row["start_date"] or "")[:10], int(target_row["id"]))

    stats = compute_leave_form_stats(
        teacher_code=code,
        exclude_id=exclude_id,
        before_sort_key=before_key,
        db_path=db_path,
    )

    return {
        "school_name": school_full,
        "area_office": area_office,
        "ministry": "กระทรวงศึกษาธิการ",
        "director_title": director_title,
        "director_name": director_name,
        "reviewer_name": reviewer_name,
        "reviewer_position": "หัวหน้างานบุคคล",
        "teacher_code": code,
        "teacher_name": teacher_name,
        "default_written_at": school_full,
        "default_position": default_position,
        "default_contact_address": default_address,
        "default_contact_phone": default_phone,
        "prior_stats": stats["prior_stats"],
        "last_leave": stats["last_leave"],
        "teachers": teachers_list,
    }


def create_leave_record(
    teacher_code: str,
    teacher_name: str,
    leave_type: str,
    start_date: str,
    end_date: Optional[str] = None,
    expected_arrival_time: Optional[str] = None,
    reason: Optional[str] = None,
    contact_phone: Optional[str] = None,
    written_at: Optional[str] = None,
    written_date: Optional[str] = None,
    subject: Optional[str] = None,
    position: Optional[str] = None,
    contact_address: Optional[str] = None,
    last_leave_type: Optional[str] = None,
    last_leave_start: Optional[str] = None,
    last_leave_end: Optional[str] = None,
    last_leave_days: Optional[int] = None,
    receipt_no: Optional[str] = None,
    receipt_date: Optional[str] = None,
    receipt_time: Optional[str] = None,
    received_by: Optional[str] = None,
    reviewer_note: Optional[str] = None,
    db_path: str = "school_archive.db",
) -> Dict[str, Any]:
    ensure_leave_schema(db_path)
    clean_type = normalize_leave_type(leave_type)
    if clean_type not in VALID_LEAVE_TYPES:
        raise ValueError(
            f"ประเภทการลาไม่ถูกต้อง: {leave_type} (ต้องเป็น ลาป่วย, ลากิจ, ลาคลอด, ลาอุปสมบท หรือ ขอเข้าสาย)"
        )

    clean_start = start_date.strip()[:10]
    end_d = end_date.strip()[:10] if end_date and end_date.strip() else clean_start
    now = datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    today_str = now.strftime("%Y-%m-%d")

    w_at = (written_at if written_at is not None else (school_profile.full_name(db_path))).strip()
    w_date = (written_date or "").strip()[:10] or today_str
    subj = (subject or "").strip() or DEFAULT_SUBJECTS.get(clean_type, "")
    pos = (position or "").strip() or "ครู"
    c_addr = (contact_address or "").strip()
    c_phone = (contact_phone or "").strip()

    # Auto-compute last_leave snapshot if not explicitly overridden
    ll_type = normalize_leave_type(last_leave_type or "") if last_leave_type else ""
    ll_start = (last_leave_start or "").strip()[:10]
    ll_end = (last_leave_end or "").strip()[:10]
    ll_days = int(last_leave_days or 0)
    if clean_type in FORM_LEAVE_TYPES and not ll_type and not ll_start:
        stats = compute_leave_form_stats(teacher_code.strip(), db_path=db_path)
        prev = stats.get("last_leave")
        if prev:
            ll_type = prev["leave_type"]
            ll_start = prev["start_date"]
            ll_end = prev["end_date"]
            ll_days = int(prev["days_count"])
    elif ll_start and not ll_days:
        ll_days = calc_days(ll_start, ll_end or ll_start)

    with get_db_connection(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO teacher_leaves (
                   teacher_code, teacher_name, leave_type, start_date, end_date,
                   expected_arrival_time, reason, contact_phone,
                   written_at, written_date, subject, position, contact_address,
                   last_leave_type, last_leave_start, last_leave_end, last_leave_days,
                   receipt_no, receipt_date, receipt_time, received_by, reviewer_note,
                   created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                teacher_code.strip(),
                teacher_name.strip(),
                clean_type,
                clean_start,
                end_d,
                (expected_arrival_time or "").strip(),
                (reason or "").strip(),
                c_phone,
                w_at,
                w_date,
                subj,
                pos,
                c_addr,
                ll_type,
                ll_start,
                ll_end,
                ll_days,
                (receipt_no or "").strip(),
                (receipt_date or "").strip(),
                (receipt_time or "").strip(),
                (received_by or "").strip(),
                (reviewer_note or "").strip(),
                now_str,
                now_str,
            ),
        )
        new_id = cursor.lastrowid
        conn.commit()
        saved = conn.execute("SELECT * FROM teacher_leaves WHERE id = ?", (new_id,)).fetchone()

    return _decorate_leave_dict(dict(saved))


def get_leaves_for_teacher(teacher_code: str, db_path: str = "school_archive.db") -> List[Dict[str, Any]]:
    ensure_leave_schema(db_path)
    with get_db_connection(db_path) as conn:
        rows = conn.execute(
            """SELECT * FROM teacher_leaves
               WHERE teacher_code = ?
               ORDER BY start_date DESC, id DESC""",
            (teacher_code.strip(),),
        ).fetchall()
        return [_decorate_leave_dict(dict(r)) for r in rows]


def get_all_leaves(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    leave_type: Optional[str] = None,
    db_path: str = "school_archive.db",
) -> List[Dict[str, Any]]:
    ensure_leave_schema(db_path)
    query = "SELECT * FROM teacher_leaves WHERE 1=1"
    params: List[Any] = []
    if start_date:
        query += " AND COALESCE(NULLIF(end_date, ''), start_date) >= ?"
        params.append(start_date.strip())
    if end_date:
        query += " AND start_date <= ?"
        params.append(end_date.strip())
    if leave_type:
        query += " AND leave_type = ?"
        params.append(normalize_leave_type(leave_type))
    query += " ORDER BY start_date DESC, id DESC"

    with get_db_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [_decorate_leave_dict(dict(r)) for r in rows]


def get_teacher_leaves_summary(db_path: str = "school_archive.db") -> List[Dict[str, Any]]:
    ensure_leave_schema(db_path)
    with get_db_connection(db_path) as conn:
        teachers = conn.execute(
            "SELECT code, name FROM school_teachers WHERE code IS NOT NULL AND TRIM(code) != '' ORDER BY id"
        ).fetchall()
        leaves = conn.execute("SELECT * FROM teacher_leaves ORDER BY start_date DESC, id DESC").fetchall()

    leaves_by_teacher: Dict[str, List[Dict[str, Any]]] = {}
    for r in leaves:
        d = _decorate_leave_dict(dict(r))
        code = d["teacher_code"]
        leaves_by_teacher.setdefault(code, []).append(d)

    summary = []
    for t in teachers:
        t_code = str(t["code"]).strip()
        t_name = str(t["name"]).strip()
        t_leaves = leaves_by_teacher.get(t_code, [])
        active_leaves = [l for l in t_leaves if (l.get("status") or "pending") not in IGNORED_STATUSES]

        kij_leaves = [l for l in active_leaves if l["leave_type"] == "ลากิจ"]
        puay_leaves = [l for l in active_leaves if l["leave_type"] == "ลาป่วย"]
        mat_leaves = [l for l in active_leaves if l["leave_type"] == "ลาคลอด"]
        ord_leaves = [l for l in active_leaves if l["leave_type"] == "ลาอุปสมบท"]
        late_leaves = [l for l in active_leaves if l["leave_type"] == "ขอเข้าสาย"]

        total_kij_times = len(kij_leaves)
        total_kij_days = sum(l["days_count"] for l in kij_leaves)

        total_puay_times = len(puay_leaves)
        total_puay_days = sum(l["days_count"] for l in puay_leaves)

        total_mat_times = len(mat_leaves)
        total_mat_days = sum(l["days_count"] for l in mat_leaves)

        total_ord_times = len(ord_leaves)
        total_ord_days = sum(l["days_count"] for l in ord_leaves)

        total_late_times = len(late_leaves)
        total_leave_times = total_kij_times + total_puay_times + total_mat_times + total_ord_times
        total_leave_days = total_kij_days + total_puay_days + total_mat_days + total_ord_days

        summary.append({
            "teacher_code": t_code,
            "teacher_name": t_name,
            "total_kij_times": total_kij_times,
            "total_kij_days": total_kij_days,
            "total_puay_times": total_puay_times,
            "total_puay_days": total_puay_days,
            "total_maternity_times": total_mat_times,
            "total_maternity_days": total_mat_days,
            "total_ordination_times": total_ord_times,
            "total_ordination_days": total_ord_days,
            "total_late_count": total_late_times,
            "total_late_times": total_late_times,
            "total_leave_times": total_leave_times,
            "total_leave_days": total_leave_days,
            "total_leaves_count": len(t_leaves),
            "leaves": t_leaves,
        })

    return summary


def delete_leave_record(
    leave_id: int,
    teacher_code: str,
    is_admin: bool = False,
    db_path: str = "school_archive.db",
) -> bool:
    ensure_leave_schema(db_path)
    with get_db_connection(db_path) as conn:
        clean_code = teacher_code.strip()
        if is_admin or school_profile.is_personnel_head(clean_code, db_path):
            cur = conn.execute("DELETE FROM teacher_leaves WHERE id = ?", (leave_id,))
        else:
            cur = conn.execute("DELETE FROM teacher_leaves WHERE id = ? AND teacher_code = ?", (leave_id, clean_code))
        conn.commit()
        return cur.rowcount > 0


def update_leave_record(
    leave_id: int,
    leave_type: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    expected_arrival_time: Optional[str] = None,
    reason: Optional[str] = None,
    contact_phone: Optional[str] = None,
    written_at: Optional[str] = None,
    written_date: Optional[str] = None,
    subject: Optional[str] = None,
    position: Optional[str] = None,
    contact_address: Optional[str] = None,
    last_leave_type: Optional[str] = None,
    last_leave_start: Optional[str] = None,
    last_leave_end: Optional[str] = None,
    last_leave_days: Optional[int] = None,
    receipt_no: Optional[str] = None,
    receipt_date: Optional[str] = None,
    receipt_time: Optional[str] = None,
    received_by: Optional[str] = None,
    reviewer_note: Optional[str] = None,
    db_path: str = "school_archive.db",
) -> Optional[Dict[str, Any]]:
    ensure_leave_schema(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db_connection(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM teacher_leaves WHERE id = ?", (leave_id,)).fetchone()
        if not row:
            return None

        cur_type = normalize_leave_type(leave_type) if leave_type else normalize_leave_type(row["leave_type"])
        if cur_type not in VALID_LEAVE_TYPES:
            raise ValueError(f"ประเภทการลาไม่ถูกต้อง: {leave_type}")

        cur_start = start_date.strip()[:10] if start_date else row["start_date"]
        cur_end = end_date.strip()[:10] if end_date else (row["end_date"] or cur_start)
        cur_time = expected_arrival_time.strip() if expected_arrival_time is not None else (row["expected_arrival_time"] or "")
        cur_reason = reason.strip() if reason is not None else (row["reason"] or "")
        cur_phone = contact_phone.strip() if contact_phone is not None else (row["contact_phone"] or "")
        cur_written_at = written_at.strip() if written_at is not None else (row["written_at"] or "")
        cur_written_date = written_date.strip()[:10] if written_date is not None else (row["written_date"] or "")
        cur_subject = subject.strip() if subject is not None else (row["subject"] or DEFAULT_SUBJECTS.get(cur_type, ""))
        cur_position = position.strip() if position is not None else (row["position"] or "ครู")
        cur_address = contact_address.strip() if contact_address is not None else (row["contact_address"] or "")
        cur_ll_type = normalize_leave_type(last_leave_type) if last_leave_type is not None else (row["last_leave_type"] or "")
        cur_ll_start = last_leave_start.strip()[:10] if last_leave_start is not None else (row["last_leave_start"] or "")
        cur_ll_end = last_leave_end.strip()[:10] if last_leave_end is not None else (row["last_leave_end"] or "")
        cur_ll_days = int(last_leave_days) if last_leave_days is not None else int(row["last_leave_days"] or 0)
        cur_rc_no = receipt_no.strip() if receipt_no is not None else (row["receipt_no"] or "")
        cur_rc_date = receipt_date.strip() if receipt_date is not None else (row["receipt_date"] or "")
        cur_rc_time = receipt_time.strip() if receipt_time is not None else (row["receipt_time"] or "")
        cur_rc_by = received_by.strip() if received_by is not None else (row["received_by"] or "")
        cur_rev_note = reviewer_note.strip() if reviewer_note is not None else (row["reviewer_note"] or "")

        conn.execute(
            """UPDATE teacher_leaves
               SET leave_type = ?, start_date = ?, end_date = ?, expected_arrival_time = ?,
                   reason = ?, contact_phone = ?,
                   written_at = ?, written_date = ?, subject = ?, position = ?, contact_address = ?,
                   last_leave_type = ?, last_leave_start = ?, last_leave_end = ?, last_leave_days = ?,
                   receipt_no = ?, receipt_date = ?, receipt_time = ?, received_by = ?, reviewer_note = ?,
                   updated_at = ?
               WHERE id = ?""",
            (
                cur_type,
                cur_start,
                cur_end,
                cur_time,
                cur_reason,
                cur_phone,
                cur_written_at,
                cur_written_date,
                cur_subject,
                cur_position,
                cur_address,
                cur_ll_type,
                cur_ll_start,
                cur_ll_end,
                cur_ll_days,
                cur_rc_no,
                cur_rc_date,
                cur_rc_time,
                cur_rc_by,
                cur_rev_note,
                now_str,
                leave_id,
            ),
        )
        conn.commit()
        updated_row = conn.execute("SELECT * FROM teacher_leaves WHERE id = ?", (leave_id,)).fetchone()
        return _decorate_leave_dict(dict(updated_row))


def update_leave_status(
    leave_id: int,
    status: str,
    approved_by: str,
    db_path: str = "school_archive.db",
) -> bool:
    ensure_leave_schema(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db_connection(db_path) as conn:
        cur = conn.execute(
            """UPDATE teacher_leaves
               SET status = ?, approved_by = ?, approved_at = ?, updated_at = ?
               WHERE id = ?""",
            (status.strip(), approved_by.strip(), now_str, now_str, leave_id),
        )
        conn.commit()
        return cur.rowcount > 0


THAI_MONTHS_FULL = [
    "",
    "มกราคม",
    "กุมภาพันธ์",
    "มีนาคม",
    "เมษายน",
    "พฤษภาคม",
    "มิถุนายน",
    "กรกฎาคม",
    "สิงหาคม",
    "กันยายน",
    "ตุลาคม",
    "พฤศจิกายน",
    "ธันวาคม",
]


def _split_thai_date(iso_str: Optional[str]) -> Tuple[str, str, str]:
    if not iso_str:
        return ("", "", "")
    try:
        d = date.fromisoformat(str(iso_str).strip()[:10])
        return (str(d.day), THAI_MONTHS_FULL[d.month], str(d.year + 543))
    except Exception:
        return (str(iso_str), "", "")


def render_official_leave_form_html(leave_id: int, db_path: str = "school_archive.db") -> Optional[str]:
    """สร้างหน้า HTML ใบลาป่วย ลากิจส่วนตัว ลาคลอด และลาอุปสมบท ขนาด A4 แนวตั้ง ตรงตามแบบฟอร์มราชการของโรงเรียน"""
    from html import escape as esc

    ensure_leave_schema(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM teacher_leaves WHERE id = ?", (leave_id,)).fetchone()
    if not row:
        return None

    rec = _decorate_leave_dict(dict(row))
    t_code = rec["teacher_code"]
    ctx = get_leave_form_context(t_code, exclude_id=leave_id, db_path=db_path)

    stats = compute_leave_form_stats(
        teacher_code=t_code,
        current_leave_type=rec["leave_type"],
        current_days=rec["days_count"],
        exclude_id=leave_id,
        before_sort_key=(rec["start_date"], rec["id"]),
        db_path=db_path,
    )

    school_name = ctx["school_name"]
    area_office = ctx["area_office"]
    director_title = ctx["director_title"]
    director_name = ctx["director_name"]
    reviewer_name = ctx["reviewer_name"]
    reviewer_position = ctx["reviewer_position"]

    written_at = rec["written_at"] or school_name
    w_day, w_month, w_year = _split_thai_date(rec["written_date"] or rec["start_date"])
    s_day, s_month, s_year = _split_thai_date(rec["start_date"])
    e_day, e_month, e_year = _split_thai_date(rec["end_date"] or rec["start_date"])

    # Last leave: use saved snapshot on the record if filled, else computed prior leave
    ll_type = rec["last_leave_type"]
    ll_start = rec["last_leave_start"]
    ll_end = rec["last_leave_end"]
    ll_days = rec["last_leave_days"]
    if not ll_type and not ll_start and stats["last_leave"]:
        prev = stats["last_leave"]
        ll_type = prev["leave_type"]
        ll_start = prev["start_date"]
        ll_end = prev["end_date"]
        ll_days = prev["days_count"]

    ll_cat = _last_leave_category(ll_type) if ll_type else ""
    ls_day, ls_month, ls_year = _split_thai_date(ll_start)
    le_day, le_month, le_year = _split_thai_date(ll_end or ll_start)
    ll_days_str = str(ll_days) if ll_days else "-"

    def chk(on: bool) -> str:
        return f'<span class="box{" checked" if on else ""}">{"&#10003;" if on else "&nbsp;"}</span>'

    def rad(on: bool) -> str:
        return f'<span class="circle{" checked" if on else ""}">{"&#10003;" if on else "&nbsp;"}</span>'

    contact_parts = [x for x in (rec["contact_address"], f"โทร. {rec['phone']}" if rec["phone"] else "") if x]
    contact_full = "  ".join(contact_parts) if contact_parts else "-"

    l_type = rec["leave_type"]
    status = rec.get("status") or "pending"

    table_trs = ""
    for tr in stats["table_rows"]:
        is_total_row = tr["leave_type"] == "รวม"
        cls = ' class="total-row"' if is_total_row else ""
        table_trs += (
            f"<tr{cls}>"
            f'<td class="type-col">{esc(tr["label"])}</td>'
            f'<td>{tr["prior_days"]}</td>'
            f'<td>{tr["prior_times"]}</td>'
            f'<td>{tr["this_days"]}</td>'
            f'<td>{tr["this_times"]}</td>'
            f'<td>{tr["total_days"]}</td>'
            f'<td>{tr["total_times"]}</td>'
            f"</tr>"
        )

    rc_date_disp = ""
    if rec["receipt_date"]:
        rd, rm, ry = _split_thai_date(rec["receipt_date"])
        rc_date_disp = f"{rd} {rm} {ry}".strip()

    return f"""<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="utf-8">
<title>ใบลา - {esc(rec['teacher_name'])} ({esc(rec['start_date'])})</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Sarabun:wght@400;600;700&display=swap" rel="stylesheet">
<style>
  @page {{ size: A4 portrait; margin: 14mm 18mm 14mm 20mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: 'TH SarabunPSK', 'TH Sarabun New', 'Sarabun', sans-serif;
    font-size: 15pt;
    line-height: 1.55;
    color: #111;
    margin: 0;
    padding: 0;
    background: #eef2f6;
  }}
  .sheet {{
    width: 210mm;
    min-height: 297mm;
    margin: 12px auto;
    padding: 14mm 18mm 14mm 20mm;
    background: #fff;
    box-shadow: 0 4px 20px rgba(15, 23, 42, 0.12);
  }}
  @media print {{
    body {{ background: #fff; font-size: 14.5pt; }}
    .sheet {{ width: auto; min-height: 0; margin: 0; padding: 0; box-shadow: none; }}
    .no-print {{ display: none !important; }}
  }}
  .toolbar {{
    position: sticky; top: 0; z-index: 10;
    background: #0f172a; color: #fff;
    padding: 10px 20px; display: flex; justify-content: space-between; align-items: center;
    font-family: 'Sarabun', sans-serif; font-size: 14px;
  }}
  .toolbar button {{
    background: #ffd95a; color: #1b0b38; border: 0; border-radius: 8px;
    padding: 8px 18px; font-family: inherit; font-size: 14px; font-weight: 700; cursor: pointer;
  }}
  h1.form-title {{
    text-align: center; font-size: 17.5pt; font-weight: 700; margin: 0 0 8px 0;
  }}
  .receipt-wrap {{ display: flex; justify-content: flex-end; margin-bottom: 6px; }}
  .receipt-box {{
    width: 48%; font-size: 13.5pt; line-height: 1.45;
    border: 1px solid #cbd5e1; padding: 6px 12px; border-radius: 4px;
  }}
  .write-place {{ text-align: right; margin: 6px 0 2px 0; }}
  .write-date {{ text-align: center; margin: 2px 0 8px 18%; }}
  .fill {{
    display: inline-block; border-bottom: 1px dotted #334155;
    padding: 0 6px; min-width: 40px; text-align: center; font-weight: 600;
  }}
  .fill-left {{ text-align: left; }}
  .indent {{ text-indent: 2.2cm; margin: 4px 0; }}
  .row-line {{ margin: 4px 0; }}
  .box {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 17px; height: 17px; border: 1.4px solid #111;
    margin: 0 5px 0 2px; font-size: 13pt; font-weight: 700; vertical-align: middle; line-height: 1;
  }}
  .circle {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 18px; height: 18px; border: 1.4px solid #111; border-radius: 50%;
    margin: 0 5px 0 2px; font-size: 12pt; font-weight: 700; vertical-align: middle; line-height: 1;
  }}
  .leave-choices {{
    display: grid; grid-template-columns: 58px 150px 1fr; align-items: center; margin: 4px 0 4px 1.2cm;
  }}
  .leave-list div {{ margin: 2px 0; }}
  .bottom-grid {{
    display: grid; grid-template-columns: 54% 46%; gap: 14px; margin-top: 14px; align-items: start;
  }}
  table.stat-table {{
    width: 100%; border-collapse: collapse; font-size: 13pt; text-align: center;
  }}
  table.stat-table th, table.stat-table td {{
    border: 1px solid #111; padding: 3px 5px;
  }}
  table.stat-table td.type-col {{ text-align: left; padding-left: 8px; }}
  table.stat-table tr.total-row td {{ font-weight: 700; background: #f8fafc; }}
  .sig-col {{ text-align: center; font-size: 14pt; padding-top: 2px; }}
  .sig-line {{ margin-top: 22px; }}
  .footer-sigs {{
    display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-top: 18px; font-size: 14pt; text-align: center;
  }}
</style>
</head>
<body>
  <div class="toolbar no-print">
    <div>แบบฟอร์มใบลาราชการ — {esc(rec['teacher_name'])} ({esc(rec['leave_type_display'])})</div>
    <button onclick="window.print()">พิมพ์ใบลา / บันทึกเป็น PDF</button>
  </div>
  <div class="sheet">
    <h1 class="form-title">ใบลาป่วย ลากิจส่วนตัว ลาคลอด และลาอุปสมบท</h1>

    <div class="receipt-wrap">
      <div class="receipt-box">
        <div style="font-weight:700;">{esc(school_name)}</div>
        <div>เลขที่รับ <span class="fill" style="min-width:120px;">{esc(rec['receipt_no'])}</span></div>
        <div>วันที่ <span class="fill" style="min-width:95px;">{esc(rc_date_disp)}</span> เวลา <span class="fill" style="min-width:55px;">{esc(rec['receipt_time'])}</span></div>
        <div>ผู้รับ <span class="fill" style="min-width:130px;">{esc(rec['received_by'])}</span></div>
      </div>
    </div>

    <div class="write-place">เขียนที่ <span class="fill fill-left" style="min-width:210px;">{esc(written_at)}</span></div>
    <div class="write-date">
      วันที่ <span class="fill" style="min-width:38px;">{esc(w_day)}</span>
      เดือน <span class="fill" style="min-width:105px;">{esc(w_month)}</span>
      พ.ศ. <span class="fill" style="min-width:60px;">{esc(w_year)}</span>
    </div>

    <div class="row-line">เรื่อง <span class="fill fill-left" style="min-width:260px;">{esc(rec['subject'])}</span></div>
    <div class="row-line">เรียน {esc(director_title)}</div>

    <div class="indent">
      ข้าพเจ้า <span class="fill" style="min-width:195px;">{esc(rec['teacher_name'])}</span>
      ตำแหน่ง <span class="fill" style="min-width:125px;">{esc(rec['position'])}</span>
      {esc(school_name)}
    </div>
    <div class="row-line">สังกัด{esc(area_office)} กระทรวงศึกษาธิการ</div>

    <div class="leave-choices">
      <div>ขอลา</div>
      <div class="leave-list">
        <div>{chk(l_type == 'ลาป่วย')} ป่วย</div>
        <div>{chk(l_type == 'ลากิจ')} กิจส่วนตัว</div>
        <div>{chk(l_type == 'ลาคลอด')} คลอดบุตร</div>
        <div>{chk(l_type == 'ลาอุปสมบท')} อุปสมบท</div>
      </div>
      <div>
        เนื่องจาก <span class="fill fill-left" style="min-width:240px; width:78%;">{esc(rec['reason'] or '-')}</span>
      </div>
    </div>

    <div class="row-line">
      ตั้งแต่วันที่ <span class="fill" style="min-width:34px;">{esc(s_day)}</span>
      เดือน <span class="fill" style="min-width:95px;">{esc(s_month)}</span>
      พ.ศ. <span class="fill" style="min-width:52px;">{esc(s_year)}</span>
      ถึงวันที่ <span class="fill" style="min-width:34px;">{esc(e_day)}</span>
      เดือน <span class="fill" style="min-width:95px;">{esc(e_month)}</span>
      พ.ศ. <span class="fill" style="min-width:52px;">{esc(e_year)}</span>
      มีกำหนด <span class="fill" style="min-width:36px;">{rec['days_count']}</span> วัน
    </div>

    <div class="row-line">
      ข้าพเจ้าได้ลา
      {chk(ll_cat == 'ป่วย')} ป่วย &nbsp;
      {chk(ll_cat == 'กิจส่วนตัว')} กิจส่วนตัว &nbsp;
      {chk(ll_cat == 'คลอดบุตรหรือลาอุปสมบท')} คลอดบุตรหรือลาอุปสมบท &nbsp;
      ครั้งสุดท้าย
    </div>
    <div class="row-line">
      ตั้งแต่วันที่ <span class="fill" style="min-width:34px;">{esc(ls_day or '-')}</span>
      เดือน <span class="fill" style="min-width:95px;">{esc(ls_month or '-')}</span>
      พ.ศ. <span class="fill" style="min-width:52px;">{esc(ls_year or '-')}</span>
      ถึงวันที่ <span class="fill" style="min-width:34px;">{esc(le_day or '-')}</span>
      เดือน <span class="fill" style="min-width:95px;">{esc(le_month or '-')}</span>
      พ.ศ. <span class="fill" style="min-width:52px;">{esc(le_year or '-')}</span>
      มีกำหนด <span class="fill" style="min-width:36px;">{esc(ll_days_str)}</span> วัน
    </div>

    <div class="row-line">
      ในระหว่างลาจะติดต่อข้าพเจ้าได้ที่ <span class="fill fill-left" style="min-width:370px; width:68%;">{esc(contact_full)}</span>
    </div>

    <div class="bottom-grid">
      <div>
        <table class="stat-table">
          <thead>
            <tr>
              <th rowspan="2" style="width:34%;">ประเภทการลา</th>
              <th colspan="2">ลามาแล้ว</th>
              <th colspan="2">ลาครั้งนี้</th>
              <th colspan="2">รวม</th>
            </tr>
            <tr>
              <th>วัน</th><th>ครั้ง</th>
              <th>วัน</th><th>ครั้ง</th>
              <th>วัน</th><th>ครั้ง</th>
            </tr>
          </thead>
          <tbody>
            {table_trs}
          </tbody>
        </table>
      </div>

      <div class="sig-col">
        <div>ขอแสดงความนับถือ</div>
        <div class="sig-line">ลงชื่อ <span class="fill" style="min-width:170px;">&nbsp;</span></div>
        <div>( {esc(rec['teacher_name'])} )</div>

        <div style="margin-top:16px; font-weight:700;">ความเห็นผู้บังคับบัญชา</div>
        <div style="margin-top:6px;">
          {rad(status == 'approved')} อนุญาต &nbsp;&nbsp;&nbsp;&nbsp;
          {rad(status == 'rejected')} ไม่อนุญาต
        </div>
      </div>
    </div>

    <div class="footer-sigs">
      <div>
        <div class="sig-line">ลงชื่อ <span class="fill" style="min-width:150px;">&nbsp;</span> ผู้ตรวจสอบ</div>
        <div>( {esc(reviewer_name or '........................................')} )</div>
        <div>ตำแหน่ง {esc(reviewer_position)}</div>
      </div>
      <div>
        <div class="sig-line">ลงชื่อ <span class="fill" style="min-width:165px;">&nbsp;</span></div>
        <div>( {esc(director_name)} )</div>
        <div>{esc(director_title)}</div>
      </div>
    </div>
  </div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# สรุปสถิติการลาและขอเข้าสายรายบุคคล (แบ่งตามรายเดือน และ รายภาคเรียน)
# ---------------------------------------------------------------------------
import calendar as _calendar

THAI_MONTHS_SHORT = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]


def _month_bounds(ym: str) -> Tuple[str, str]:
    y, m = int(ym[:4]), int(ym[5:7])
    last_day = _calendar.monthrange(y, m)[1]
    return (f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last_day:02d}")


def _short_thai_span(s_iso: str, e_iso: str) -> str:
    try:
        s = date.fromisoformat(s_iso[:10])
        e = date.fromisoformat((e_iso or s_iso)[:10])
        yr = (e.year + 543) % 100
        if s == e:
            return f"{s.day} {THAI_MONTHS_SHORT[s.month]} {yr:02d}"
        if s.month == e.month and s.year == e.year:
            return f"{s.day}–{e.day} {THAI_MONTHS_SHORT[e.month]} {yr:02d}"
        return f"{s.day} {THAI_MONTHS_SHORT[s.month]}–{e.day} {THAI_MONTHS_SHORT[e.month]} {yr:02d}"
    except Exception:
        return s_iso


def _overlap_days(s_iso: str, e_iso: str, p_start: str, p_end: str) -> Optional[Tuple[str, str, int]]:
    a = max(s_iso[:10], p_start)
    b = min((e_iso or s_iso)[:10], p_end)
    if a > b:
        return None
    d1 = date.fromisoformat(a)
    d2 = date.fromisoformat(b)
    return (a, b, (d2 - d1).days + 1)


def _aggregate_leaves_for_range(leaves: List[Dict[str, Any]], p_start: str, p_end: str) -> Dict[str, Any]:
    """
    อ้างอิงตามข้อมูลใบลาโดยตรง (1 ใบลา = 1 ครั้ง และนับจำนวนวันรวมตามใบลา เช่น ลาต่อเนื่อง 3 วัน = 1 ครั้ง 3 วัน)
    โดยใบลาจะอยู่ในช่วงเดือน/ภาคเรียนที่วันเริ่มต้นการลา (start_date) ตกอยู่ในช่วง [p_start, p_end]
    ทำให้ไม่เกิดการหั่นใบลาต่อเนื่องข้ามเดือนออกเป็น 2 ครั้ง และผลรวมทุกเดือนเท่ากับยอดรวมทั้งภาคเรียนพอดี
    """
    counts = {
        "puay_times": 0, "puay_days": 0,
        "kij_times": 0, "kij_days": 0,
        "mat_times": 0, "mat_days": 0,
        "ord_times": 0, "ord_days": 0,
        "late_times": 0,
    }
    matched_leaves: List[Dict[str, Any]] = []
    note_groups: Dict[str, List[str]] = {"ป่วย": [], "กิจ": [], "คลอด": [], "อุปสมบท": [], "เข้าสาย": []}

    # Order chronologically for readable date notes
    for lv in sorted(leaves, key=lambda x: (x.get("start_date") or "", x.get("id") or 0)):
        st = (lv.get("status") or "pending").strip()
        if st in IGNORED_STATUSES:
            continue
        lt = lv["leave_type"]
        s_d = lv["start_date"][:10]
        if not (p_start <= s_d <= p_end):
            continue
        e_d = s_d if lt == "ขอเข้าสาย" else (lv["end_date"] or s_d)[:10]
        form_days = 0 if lt == "ขอเข้าสาย" else int(lv.get("days_count") or calc_days(s_d, e_d))
        item_copy = dict(lv)
        item_copy["period_days"] = form_days
        matched_leaves.append(item_copy)

        span_txt = _short_thai_span(s_d, e_d)
        if lt == "ลาป่วย":
            counts["puay_times"] += 1
            counts["puay_days"] += form_days
            note_groups["ป่วย"].append(f"{span_txt} ({form_days} วัน)")
        elif lt == "ลากิจ":
            counts["kij_times"] += 1
            counts["kij_days"] += form_days
            note_groups["กิจ"].append(f"{span_txt} ({form_days} วัน)")
        elif lt == "ลาคลอด":
            counts["mat_times"] += 1
            counts["mat_days"] += form_days
            note_groups["คลอด"].append(f"{span_txt} ({form_days} วัน)")
        elif lt == "ลาอุปสมบท":
            counts["ord_times"] += 1
            counts["ord_days"] += form_days
            note_groups["อุปสมบท"].append(f"{span_txt} ({form_days} วัน)")
        elif lt == "ขอเข้าสาย":
            counts["late_times"] += 1
            t_str = lv.get("late_time") or lv.get("expected_arrival_time") or ""
            note_groups["เข้าสาย"].append(f"{span_txt}{f' ({t_str})' if t_str else ''}")

    total_leave_times = counts["puay_times"] + counts["kij_times"] + counts["mat_times"] + counts["ord_times"]
    total_leave_days = counts["puay_days"] + counts["kij_days"] + counts["mat_days"] + counts["ord_days"]

    note_parts = []
    for k in ("ป่วย", "กิจ", "คลอด", "อุปสมบท", "เข้าสาย"):
        if note_groups[k]:
            note_parts.append(f"{k}: {', '.join(note_groups[k])}")

    return {
        **counts,
        "total_leave_times": total_leave_times,
        "total_leave_days": total_leave_days,
        "total_records": total_leave_times + counts["late_times"],
        "date_notes": " • ".join(note_parts) if note_parts else "-",
        "leaves": list(reversed(matched_leaves)),
    }


def get_period_leave_summary(
    mode: str = "month",  # 'month' | 'term'
    term: Optional[str] = None,
    year: Optional[str] = None,
    month_key: Optional[str] = None,  # 'YYYY-MM'
    teacher_code: Optional[str] = None,
    db_path: str = "school_archive.db",
) -> Dict[str, Any]:
    """
    สรุปสถิติวันลาและขอเข้าสายแบบ 'ข้อมูลรายบุคคล' (1 แถวต่อครู 1 ท่าน)
    แบ่งเป็น:
      - mode='month': สรุปรายเดือน (เลือกเดือนในภาคเรียน)
      - mode='term':  สรุปรายภาคเรียน (รวมทั้งภาคเรียน + แยกรายเดือนเมื่อดูรายคน)
    """
    import database

    ensure_leave_schema(db_path)
    clean_mode = "term" if (mode or "").strip().lower() == "term" else "month"

    with get_db_connection(db_path) as conn:
        teacher_rows_db = conn.execute(
            "SELECT code, name FROM school_teachers WHERE code IS NOT NULL AND TRIM(code) != '' ORDER BY id"
        ).fetchall()
        all_leave_rows = conn.execute(
            "SELECT * FROM teacher_leaves ORDER BY start_date DESC, id DESC"
        ).fetchall()

    sem_rows = database.get_semester_configs(db_path=db_path)
    semesters = [
        {
            "term": str(r["term"]).strip(),
            "year": str(r["year"]).strip(),
            "label": str(r.get("title") or f"ภาคเรียนที่ {r['term']}/{r['year']}").strip(),
            "is_default": bool(r.get("is_default")),
        }
        for r in sem_rows
        if r.get("is_active", 1)
    ]
    if not semesters:
        semesters = [{"term": "2", "year": "2569", "label": "ปีการศึกษา 2569 ภาคเรียนที่ 2", "is_default": True}]

    default_sem = next((s for s in semesters if s["is_default"]), semesters[-1])
    sel_term = (term or "").strip() or default_sem["term"]
    sel_year = (year or "").strip() or default_sem["year"]

    start_sem = database.get_semester_start_date(sel_term, sel_year, db_path=db_path)
    sem_dates = database.compute_100_dates(start_sem, sel_term, sel_year)
    seen_ym: List[str] = []
    for d in sem_dates:
        ym = d[:7]
        if not seen_ym or seen_ym[-1] != ym:
            seen_ym.append(ym)

    decorated_all = [_decorate_leave_dict(dict(r)) for r in all_leave_rows]
    active_all = [l for l in decorated_all if (l.get("status") or "pending") not in IGNORED_STATUSES]

    # Build month metadata with active record counts (by leave form start_date)
    months_meta: List[Dict[str, Any]] = []
    for ym in seen_ym:
        ms, me = _month_bounds(ym)
        y_int, m_int = int(ym[:4]), int(ym[5:7])
        rec_cnt = sum(1 for lv in active_all if ms <= lv["start_date"][:10] <= me)
        months_meta.append({
            "key": ym,
            "year": y_int,
            "month": m_int,
            "thai_year": y_int + 543,
            "label": f"{THAI_MONTHS_FULL[m_int]} {y_int + 543}",
            "short_label": f"{THAI_MONTHS_SHORT[m_int]} {(y_int + 543) % 100:02d}",
            "start_date": ms,
            "end_date": me,
            "record_count": rec_cnt,
        })

    # Smart default month: requested month if valid, else today's month if it has records (or if no month has records),
    # else the most recent month in this semester that has records.
    today_ym = datetime.now().strftime("%Y-%m")
    valid_keys = {m["key"] for m in months_meta}
    if month_key and month_key.strip() in valid_keys:
        sel_month = month_key.strip()
    else:
        with_data = [m["key"] for m in months_meta if m["record_count"] > 0 and m["key"] <= today_ym]
        if today_ym in valid_keys and any(m["key"] == today_ym and m["record_count"] > 0 for m in months_meta):
            sel_month = today_ym
        elif with_data:
            sel_month = with_data[-1]
        elif today_ym in valid_keys:
            sel_month = today_ym
        else:
            sel_month = months_meta[0]["key"]

    term_start = months_meta[0]["start_date"]
    term_end = months_meta[-1]["end_date"]

    if clean_mode == "month":
        m_obj = next(m for m in months_meta if m["key"] == sel_month)
        p_start, p_end = m_obj["start_date"], m_obj["end_date"]
        period_title = f"ประจำเดือน{m_obj['label']} (ภาคเรียนที่ {sel_term}/{sel_year})"
    else:
        p_start, p_end = term_start, term_end
        first_lbl = months_meta[0]["label"]
        last_lbl = months_meta[-1]["label"]
        period_title = f"สรุปรายภาคเรียน ภาคเรียนที่ {sel_term} ปีการศึกษา {sel_year} ({first_lbl} – {last_lbl})"

    # Group leaves by teacher & remember latest position
    leaves_by_code: Dict[str, List[Dict[str, Any]]] = {}
    pos_by_code: Dict[str, str] = {}
    for lv in decorated_all:
        tc = lv["teacher_code"]
        leaves_by_code.setdefault(tc, []).append(lv)
        if tc not in pos_by_code and lv.get("position") and lv["position"] != "ครู":
            pos_by_code[tc] = lv["position"]

    req_tcode = (teacher_code or "").strip()
    filter_single = bool(req_tcode and req_tcode.lower() != "all")

    teachers_out: List[Dict[str, Any]] = []
    totals = {
        "puay_times": 0, "puay_days": 0,
        "kij_times": 0, "kij_days": 0,
        "mat_times": 0, "mat_days": 0,
        "ord_times": 0, "ord_days": 0,
        "total_leave_times": 0, "total_leave_days": 0,
        "late_times": 0, "total_records": 0,
        "teachers_with_leave": 0,
        "teachers_with_late": 0,
    }

    for r in teacher_rows_db:
        tc = str(r["code"]).strip()
        tn = str(r["name"] or "").strip()
        if database.is_school_director(tc, tn, db_path):
            continue
        if filter_single and tc != req_tcode:
            continue
        agg = _aggregate_leaves_for_range(leaves_by_code.get(tc, []), p_start, p_end)
        pos = pos_by_code.get(tc, "ครู")
        row_dict = {
            "teacher_code": tc,
            "teacher_name": tn,
            "position": pos,
            **agg,
        }
        teachers_out.append(row_dict)

        for k in (
            "puay_times", "puay_days", "kij_times", "kij_days",
            "mat_times", "mat_days", "ord_times", "ord_days",
            "total_leave_times", "total_leave_days", "late_times", "total_records",
        ):
            totals[k] += agg[k]
        if agg["total_leave_times"] > 0:
            totals["teachers_with_leave"] += 1
        if agg["late_times"] > 0:
            totals["teachers_with_late"] += 1

    # When filtering 1 teacher in semester mode, also build per-month breakdown for that teacher
    monthly_breakdown: List[Dict[str, Any]] = []
    if filter_single and teachers_out:
        tc_only = teachers_out[0]["teacher_code"]
        t_lvs = leaves_by_code.get(tc_only, [])
        for m in months_meta:
            m_agg = _aggregate_leaves_for_range(t_lvs, m["start_date"], m["end_date"])
            monthly_breakdown.append({
                "month_key": m["key"],
                "month_label": m["label"],
                **m_agg,
            })

    all_roster = [
        {"teacher_code": str(r["code"]).strip(), "teacher_name": str(r["name"] or "").strip()}
        for r in teacher_rows_db
        if not database.is_school_director(str(r["code"]).strip(), str(r["name"] or "").strip(), db_path)
    ]

    return {
        "mode": clean_mode,
        "term": sel_term,
        "year": sel_year,
        "month": sel_month,
        "period_start": p_start,
        "period_end": p_end,
        "period_title": period_title,
        "teacher_code": req_tcode if filter_single else "all",
        "semesters": semesters,
        "months": months_meta,
        "roster": all_roster,
        "teachers": teachers_out,
        "totals": totals,
        "monthly_breakdown": monthly_breakdown,
    }


def render_period_leave_report_html(
    mode: str = "month",
    term: Optional[str] = None,
    year: Optional[str] = None,
    month_key: Optional[str] = None,
    teacher_code: Optional[str] = None,
    can_pick_all: bool = True,
    db_path: str = "school_archive.db",
) -> str:
    """สร้างหน้า HTML พิมพ์รายงานสรุปสถิติการลาและขอเข้าสายรายบุคคล (แบ่งรายเดือน / รายภาคเรียน) ขนาด A4 แนวนอน"""
    from html import escape as esc

    data = get_period_leave_summary(
        mode=mode,
        term=term,
        year=year,
        month_key=month_key,
        teacher_code=teacher_code,
        db_path=db_path,
    )

    school_full = school_profile.full_name(db_path)
    area_office = school_profile.get("school_area_office", db_path) or ""
    director_title = school_profile.director_title(db_path) or f"ผู้อำนวยการ{school_full}"
    director_name = school_profile.DIRECTOR_NAME
    head_name = ""
    head_code = school_profile.personnel_head_code(db_path)

    with get_db_connection(db_path) as conn:
        try:
            sig = conn.execute("SELECT * FROM school_signatories ORDER BY id DESC LIMIT 1").fetchone()
            if sig:
                if sig["school_name"]:
                    raw_sn = str(sig["school_name"]).strip()
                    school_full = raw_sn if raw_sn.startswith("โรงเรียน") else f"โรงเรียน{raw_sn}"
                if sig["director_name"]:
                    director_name = str(sig["director_name"]).strip()
                if "director_title" in sig.keys() and sig["director_title"]:
                    raw_dt = str(sig["director_title"]).strip()
                    director_title = raw_dt
        except Exception:
            pass
        if head_code:
            hr = conn.execute("SELECT name FROM school_teachers WHERE code = ?", (head_code,)).fetchone()
            if hr and hr["name"]:
                head_name = str(hr["name"]).strip()

    now = datetime.now()
    now_th = f"{now.day} {THAI_MONTHS_FULL[now.month]} พ.ศ. {now.year + 543}"

    tot = data["totals"]
    is_single = data["teacher_code"] != "all" and len(data["teachers"]) == 1
    target_label = (
        f"{data['teachers'][0]['teacher_name']} (รหัส {data['teachers'][0]['teacher_code']})"
        if is_single
        else f"ข้าราชการครูและบุคลากรทุกคน ({len(data['teachers'])} คน)"
    )

    def cell_num(v: int, bold: bool = False) -> str:
        if v == 0:
            return '<span class="zero">–</span>'
        return f"<strong>{v}</strong>" if bold else str(v)

    # Table Body:
    # - Normal (all teachers, or single teacher in month mode): 1 row per teacher!
    # - Single teacher in semester mode: 1 row per month of the semester!
    if is_single and data["mode"] == "term" and data["monthly_breakdown"]:
        first_col_header = "เดือน"
        second_col_header = "ชื่อ - สกุล"
        t_name_single = data["teachers"][0]["teacher_name"]
        body_rows = ""
        for idx, mb in enumerate(data["monthly_breakdown"], 1):
            body_rows += (
                f"<tr>"
                f'<td class="c">{idx}</td>'
                f'<td class="l"><strong>{esc(mb["month_label"])}</strong></td>'
                f'<td class="l">{esc(t_name_single)}</td>'
                f'<td class="c">{cell_num(mb["puay_times"])}</td>'
                f'<td class="c">{cell_num(mb["puay_days"])}</td>'
                f'<td class="c">{cell_num(mb["kij_times"])}</td>'
                f'<td class="c">{cell_num(mb["kij_days"])}</td>'
                f'<td class="c">{cell_num(mb["mat_times"])}</td>'
                f'<td class="c">{cell_num(mb["mat_days"])}</td>'
                f'<td class="c">{cell_num(mb["ord_times"])}</td>'
                f'<td class="c">{cell_num(mb["ord_days"])}</td>'
                f'<td class="c tot-col">{cell_num(mb["total_leave_times"], True)}</td>'
                f'<td class="c tot-col">{cell_num(mb["total_leave_days"], True)}</td>'
                f'<td class="c">{cell_num(mb["late_times"], True)}</td>'
                f'<td class="l note-col">{esc(mb["date_notes"])}</td>'
                f"</tr>"
            )
    else:
        first_col_header = "ชื่อ - สกุล"
        second_col_header = "ตำแหน่ง"
        body_rows = ""
        for idx, t in enumerate(data["teachers"], 1):
            body_rows += (
                f"<tr>"
                f'<td class="c">{idx}</td>'
                f'<td class="l"><strong>{esc(t["teacher_name"])}</strong></td>'
                f'<td class="c">{esc(t["position"])}</td>'
                f'<td class="c">{cell_num(t["puay_times"])}</td>'
                f'<td class="c">{cell_num(t["puay_days"])}</td>'
                f'<td class="c">{cell_num(t["kij_times"])}</td>'
                f'<td class="c">{cell_num(t["kij_days"])}</td>'
                f'<td class="c">{cell_num(t["mat_times"])}</td>'
                f'<td class="c">{cell_num(t["mat_days"])}</td>'
                f'<td class="c">{cell_num(t["ord_times"])}</td>'
                f'<td class="c">{cell_num(t["ord_days"])}</td>'
                f'<td class="c tot-col">{cell_num(t["total_leave_times"], True)}</td>'
                f'<td class="c tot-col">{cell_num(t["total_leave_days"], True)}</td>'
                f'<td class="c">{cell_num(t["late_times"], True)}</td>'
                f'<td class="l note-col">{esc(t["date_notes"])}</td>'
                f"</tr>"
            )

    if not body_rows:
        body_rows = '<tr><td colspan="15" class="c" style="padding:18px;color:#64748b;">ไม่พบข้อมูลครูในระบบ</td></tr>'
    else:
        body_rows += (
            f'<tr class="grand-total">'
            f'<td colspan="3" class="c">รวมทั้งสิ้น</td>'
            f'<td class="c">{tot["puay_times"]}</td>'
            f'<td class="c">{tot["puay_days"]}</td>'
            f'<td class="c">{tot["kij_times"]}</td>'
            f'<td class="c">{tot["kij_days"]}</td>'
            f'<td class="c">{tot["mat_times"]}</td>'
            f'<td class="c">{tot["mat_days"]}</td>'
            f'<td class="c">{tot["ord_times"]}</td>'
            f'<td class="c">{tot["ord_days"]}</td>'
            f'<td class="c">{tot["total_leave_times"]}</td>'
            f'<td class="c">{tot["total_leave_days"]}</td>'
            f'<td class="c">{tot["late_times"]}</td>'
            f'<td class="l note-col">ผู้ลา {tot["teachers_with_leave"]} คน • ขอเข้าสาย {tot["teachers_with_late"]} คน</td>'
            f"</tr>"
        )

    # Interactive toolbar controls (screen only, hidden when printing)
    sem_opts = "".join(
        f'<option value="{esc(s["term"])}|{esc(s["year"])}"'
        f'{" selected" if s["term"] == data["term"] and s["year"] == data["year"] else ""}>'
        f'ภาคเรียนที่ {esc(s["term"])}/{esc(s["year"])}</option>'
        for s in data["semesters"]
    )
    month_pills = "".join(
        f'<a class="pill{" active" if m["key"] == data["month"] else ""}" '
        f'href="?mode=month&term={esc(data["term"])}&year={esc(data["year"])}&month={esc(m["key"])}&teacher_code={esc(data["teacher_code"])}">'
        f'{esc(m["label"])}{" (" + str(m["record_count"]) + ")" if m["record_count"] else ""}</a>'
        for m in data["months"]
    )
    teacher_opts = ""
    if can_pick_all:
        teacher_opts = (
            f'<option value="all"{" selected" if data["teacher_code"] == "all" else ""}>ครูทุกคน (สรุปรายบุคคล)</option>'
            + "".join(
                f'<option value="{esc(r["teacher_code"])}"'
                f'{" selected" if r["teacher_code"] == data["teacher_code"] else ""}>'
                f'{esc(r["teacher_name"])} (รหัส {esc(r["teacher_code"])})</option>'
                for r in data["roster"]
            )
        )

    mode_m_cls = "mode-btn active" if data["mode"] == "month" else "mode-btn"
    mode_t_cls = "mode-btn active" if data["mode"] == "term" else "mode-btn"

    return f"""<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="utf-8">
<title>รายงานสรุปสถิติการลาและขอเข้าสายรายบุคคล - {esc(school_full)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Sarabun:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  @page {{ size: A4 landscape; margin: 11mm 13mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: 'Sarabun', 'TH Sarabun New', Tahoma, sans-serif;
    font-size: 10.5pt; line-height: 1.45; color: #0f172a;
    margin: 0; padding: 0; background: #f1f5f9;
  }}
  .toolbar {{
    background: #0f172a; color: #fff; padding: 12px 20px;
    position: sticky; top: 0; z-index: 20;
    box-shadow: 0 2px 10px rgba(0,0,0,0.18);
  }}
  .toolbar-top {{
    display: flex; flex-wrap: wrap; gap: 12px; align-items: center; justify-content: space-between;
  }}
  .mode-group {{ display: inline-flex; background: #1e293b; border-radius: 8px; padding: 3px; gap: 4px; }}
  .mode-btn {{
    color: #cbd5e1; text-decoration: none; padding: 6px 14px; border-radius: 6px;
    font-weight: 700; font-size: 13px;
  }}
  .mode-btn.active {{ background: #10b981; color: #052e16; }}
  .toolbar select {{
    font-family: inherit; font-size: 13px; padding: 6px 10px; border-radius: 6px;
    border: 1px solid #475569; background: #1e293b; color: #fff;
  }}
  .month-bar {{
    display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; padding-top: 10px;
    border-top: 1px solid #1e293b;
  }}
  .pill {{
    color: #e2e8f0; background: #1e293b; text-decoration: none;
    padding: 4px 12px; border-radius: 999px; font-size: 12.5px; border: 1px solid #334155;
  }}
  .pill.active {{ background: #ffd95a; color: #1b0b38; border-color: #ffd95a; font-weight: 800; }}
  .print-btn {{
    font-family: inherit; font-size: 13.5px; padding: 8px 18px;
    background: #ffd95a; color: #1b0b38; border: 0; border-radius: 8px;
    cursor: pointer; font-weight: 800;
  }}
  .page {{
    max-width: 297mm; margin: 16px auto; background: #fff;
    padding: 14mm 15mm; border-radius: 8px;
    box-shadow: 0 4px 18px rgba(15,23,42,0.08);
  }}
  .header {{
    text-align: center; margin-bottom: 12px; border-bottom: 2px solid #0f172a; padding-bottom: 10px;
  }}
  .school-title {{ font-size: 15.5pt; font-weight: 800; color: #0f172a; }}
  .sub-title {{ font-size: 12.5pt; font-weight: 700; color: #1e293b; margin-top: 2px; }}
  .period-badge {{ font-size: 11.5pt; font-weight: 700; color: #047857; margin-top: 3px; }}
  .meta {{ font-size: 9.8pt; color: #475569; margin-top: 3px; }}
  .summary-bar {{ display: flex; gap: 10px; margin-bottom: 12px; }}
  .sum-card {{
    flex: 1; border: 1px solid #cbd5e1; border-radius: 8px; padding: 7px 10px;
    background: #f8fafc; text-align: center;
  }}
  .sum-title {{ font-size: 9.5pt; font-weight: 700; color: #475569; }}
  .sum-val {{ font-size: 13pt; font-weight: 800; margin-top: 1px; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 18px; }}
  th, td {{ border: 1px solid #64748b; padding: 4.5px 6px; font-size: 9.8pt; vertical-align: middle; }}
  th {{ background: #f1f5f9; font-weight: 800; color: #0f172a; text-align: center; }}
  td.c {{ text-align: center; font-variant-numeric: tabular-nums; }}
  td.l {{ text-align: left; }}
  td.tot-col {{ background: #f0fdf4; }}
  td.note-col {{ font-size: 9pt; color: #334155; }}
  .zero {{ color: #94a3b8; }}
  tr.grand-total td {{ background: #e2e8f0; font-weight: 800; font-size: 10pt; }}
  .signatures {{ margin-top: 26px; display: flex; justify-content: space-between; page-break-inside: avoid; }}
  .sig-block {{ text-align: center; width: 42%; font-size: 10.5pt; }}
  .sig-line {{ margin-top: 36px; border-bottom: 1px dotted #475569; width: 82%; margin-left: auto; margin-right: auto; }}
  @media print {{
    body {{ background: #fff; }}
    .no-print {{ display: none !important; }}
    .page {{ max-width: none; margin: 0; padding: 0; box-shadow: none; border-radius: 0; }}
  }}
</style>
<script>
  function navReport(extra) {{
    const p = new URLSearchParams(window.location.search);
    for (const [k, v] of Object.entries(extra)) p.set(k, v);
    window.location.search = p.toString();
  }}
</script>
</head>
<body>
<div class="toolbar no-print">
  <div class="toolbar-top">
    <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;">
      <div class="mode-group">
        <a class="{mode_m_cls}" href="?mode=month&term={esc(data['term'])}&year={esc(data['year'])}&month={esc(data['month'])}&teacher_code={esc(data['teacher_code'])}">สรุปรายเดือน</a>
        <a class="{mode_t_cls}" href="?mode=term&term={esc(data['term'])}&year={esc(data['year'])}&teacher_code={esc(data['teacher_code'])}">สรุปรายภาคเรียน</a>
      </div>
      <select onchange="const [t,y]=this.value.split('|'); navReport({{term:t, year:y}});">
        {sem_opts}
      </select>
      {f'<select onchange="navReport({{teacher_code:this.value}});">{teacher_opts}</select>' if teacher_opts else ''}
    </div>
    <button class="print-btn" onclick="window.print()">สั่งพิมพ์รายงาน / บันทึกเป็น PDF</button>
  </div>
  {f'<div class="month-bar">{month_pills}</div>' if data['mode'] == 'month' else ''}
</div>

<div class="page">
  <div class="header">
    <div class="school-title">{esc(school_full)}{f'  {esc(area_office)}' if area_office else ''}</div>
    <div class="sub-title">แบบสรุปสถิติการลาและการขอเข้าสายของข้าราชการครูและบุคลากรทางการศึกษา (ข้อมูลรายบุคคล)</div>
    <div class="period-badge">{esc(data['period_title'])}</div>
    <div class="meta">
      กลุ่มเป้าหมาย: <strong>{esc(target_label)}</strong> • ข้อมูล ณ วันที่ {now_th}
      {f' • ผู้จัดทำรายงาน: {esc(head_name)} (หัวหน้างานบุคคล)' if head_name else ''}
    </div>
  </div>

  <div class="summary-bar">
    <div class="sum-card" style="border-left: 4px solid #dc2626;">
      <div class="sum-title">ลาป่วยรวม</div>
      <div class="sum-val" style="color: #b91c1c;">{tot['puay_times']} ครั้ง ({tot['puay_days']} วัน)</div>
    </div>
    <div class="sum-card" style="border-left: 4px solid #d97706;">
      <div class="sum-title">ลากิจส่วนตัวรวม</div>
      <div class="sum-val" style="color: #b45309;">{tot['kij_times']} ครั้ง ({tot['kij_days']} วัน)</div>
    </div>
    <div class="sum-card" style="border-left: 4px solid #db2777;">
      <div class="sum-title">ลาคลอด / อุปสมบท</div>
      <div class="sum-val" style="color: #9d174d;">{tot['mat_times'] + tot['ord_times']} ครั้ง ({tot['mat_days'] + tot['ord_days']} วัน)</div>
    </div>
    <div class="sum-card" style="border-left: 4px solid #059669;">
      <div class="sum-title">รวมวันลาทั้งหมด</div>
      <div class="sum-val" style="color: #047857;">{tot['total_leave_times']} ครั้ง ({tot['total_leave_days']} วัน)</div>
    </div>
    <div class="sum-card" style="border-left: 4px solid #4f46e5;">
      <div class="sum-title">ขอเข้าสายรวม</div>
      <div class="sum-val" style="color: #4338ca;">{tot['late_times']} ครั้ง</div>
    </div>
  </div>

  <table>
    <thead>
      <tr>
        <th rowspan="2" style="width:4%;">ที่</th>
        <th rowspan="2" style="width:18%;">{first_col_header}</th>
        <th rowspan="2" style="width:9%;">{second_col_header}</th>
        <th colspan="2" style="width:10%;">ลาป่วย</th>
        <th colspan="2" style="width:10%;">ลากิจส่วนตัว</th>
        <th colspan="2" style="width:9%;">ลาคลอด</th>
        <th colspan="2" style="width:9%;">ลาอุปสมบท</th>
        <th colspan="2" style="width:11%;background:#ecfdf5;">รวมการลาทั้งหมด</th>
        <th rowspan="2" style="width:6%;">ขอเข้าสาย<br>(ครั้ง)</th>
        <th rowspan="2" style="width:14%;">อ้างอิงใบลา / วันที่ลา</th>
      </tr>
      <tr>
        <th>ครั้ง</th><th>รวมวัน</th>
        <th>ครั้ง</th><th>รวมวัน</th>
        <th>ครั้ง</th><th>รวมวัน</th>
        <th>ครั้ง</th><th>รวมวัน</th>
        <th style="background:#ecfdf5;">ครั้ง</th><th style="background:#ecfdf5;">รวมวัน</th>
      </tr>
    </thead>
    <tbody>
      {body_rows}
    </tbody>
  </table>

  <div class="signatures">
    <div class="sig-block">
      <div>ขอรับรองว่าข้อมูลถูกต้องตามความเป็นจริง</div>
      <div class="sig-line"></div>
      <div style="margin-top: 5px;">( {esc(head_name) if head_name else '.' * 40} )</div>
      <div style="font-size: 9.8pt; color: #475569;">ตำแหน่ง หัวหน้างานบุคคล</div>
      <div style="font-size: 9.5pt; color: #64748b; margin-top: 2px;">วันที่ ........ เดือน .................... พ.ศ. ...........</div>
    </div>
    <div class="sig-block">
      <div>ทราบและพิจารณา</div>
      <div class="sig-line"></div>
      <div style="margin-top: 5px;">( {esc(director_name)} )</div>
      <div style="font-size: 9.8pt; color: #475569;">ตำแหน่ง {esc(director_title)}</div>
      <div style="font-size: 9.5pt; color: #64748b; margin-top: 2px;">วันที่ ........ เดือน .................... พ.ศ. ...........</div>
    </div>
  </div>
</div>
</body>
</html>"""

