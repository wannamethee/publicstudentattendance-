"""
บัญชีลงเวลาการร่วมกิจกรรม (ตัวช่วย AI > บัญชีลงเวลา), asked for by the owner on 2026-12-10.

One A4 form like the school's own "บัญชีลงเวลาการร่วมกิจกรรมประชุมผู้ปกครอง": three centred heading lines
(title / place / date), then a table of the teachers and staff (ที่ / ชื่อ-สกุล / ลายมือชื่อ / เวลามา / ลายมือชื่อ / เวลากลับ)
and one table per class level of the chosen semester. The student table is either "ผู้ปกครอง" (ชื่อผู้ปกครอง + เบอร์โทรศัพท์,
left empty to be written by hand, as in the sample) or "ลงชื่อมา-กลับ" (the same columns as the teachers). Each class
level starts on its own page and the heading is repeated on every page, so any page can be handed out alone.

  * Names are printed as stored (with คำนำหน้า). No phone numbers, ID numbers or guardian data are filled in: the
    form is for hand-writing.
  * The date line is worked out here from the real calendar (วัน...ที่ ๑๕ เดือน...พ.ศ. ๒๕๖๙, Thai digits); only the
    title wording can come from the AI (ai_assist.suggest_sign_sheet_titles), which sees the activity text and nothing else.
  * Word (.docx) is built with python-docx; the PDF is that file converted the same way as the other reports
    (home_visit_exporter.convert_docx_to_pdf: Word on this PC, LibreOffice on the Linux / cloud server).
  * Nothing is stored: every download is built fresh from the semester's lists.
"""
import io
import re
import tempfile
import threading
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import docx
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt

import database
import school_profile

DB = "school_archive.db"
FONT = "TH SarabunPSK"            # the font of the ปพ.5 template: installed on the school PC, bundled with the Linux / cloud image
SIZE = 16
THAI_DIGITS = str.maketrans("0123456789", "๐๑๒๓๔๕๖๗๘๙")
MONTHS = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน",
          "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
WEEKDAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]      # date.weekday(): Monday = 0
STUDENT_COLS = ("guardian", "sign")
MAX_BLANK_ROWS = 10
ROWS_PER_PAGE = {False: 25, True: 15}          # names on a full page (portrait / landscape): leaves room for a name that wraps
PAGE_ROWS = {False: 27, True: 17}              # rows of any kind that fit on a page: the spare rows on the last page stop here
_convert_lock = threading.Lock()               # Word / LibreOffice convert one file at a time


def thai_digits(text: Any) -> str:
    return str(text if text is not None else "").translate(THAI_DIGITS)


# ---------------------------------------------------------------- headings
def date_line(iso: str) -> str:
    """'2026-06-15' -> 'วันจันทร์ ที่ ๑๕ เดือนมิถุนายน พ.ศ. ๒๕๖๙' (calendar year + 543)."""
    try:
        d = date.fromisoformat(str(iso).strip()[:10])
    except ValueError:
        raise ValueError("วันที่จัดกิจกรรมไม่ถูกต้อง") from None
    return f"วัน{WEEKDAYS[d.weekday()]} ที่ {thai_digits(d.day)} เดือน{MONTHS[d.month]} พ.ศ. {thai_digits(d.year + 543)}"


def _school_place(db_path: str) -> str:
    """'โรงเรียน… อำเภอ… จังหวัด…' from the school profile."""
    district = re.sub(r"^อำเภอ\s*", "", school_profile.get("school_district", db_path))
    province = re.sub(r"^จังหวัด\s*", "", school_profile.get("school_province", db_path))
    return " ".join(x for x in (school_profile.full_name(db_path),
                                f"อำเภอ{district}" if district else "", f"จังหวัด{province}" if province else "") if x)


def default_lines(year: str, activity: str = "", place: str = "", iso_date: str = "", db_path: str = DB) -> List[str]:
    """The three heading lines before the teacher edits them. The activity is what follows 'การร่วมกิจกรรม'."""
    activity = " ".join(str(activity or "").split())
    title = f"บัญชีลงเวลาการร่วมกิจกรรม{activity}".rstrip()
    if str(year or "").strip():
        title += f" ประจำปี {thai_digits(str(year).strip())}"
    place = " ".join(str(place or "").split())
    where = (f"ณ {place} " if place else "") + _school_place(db_path)
    return [title, where.strip(), date_line(iso_date) if str(iso_date or "").strip() else ""]


# ---------------------------------------------------------------- who is on the form
def staff(db_path: str = DB) -> List[Dict[str, Any]]:
    """Everyone in school_teachers, the director first (the order of the school's own form), then by id."""
    with database.get_connection(db_path) as conn:
        rows = conn.execute("SELECT id, code, name FROM school_teachers ORDER BY id;").fetchall()
    out = []
    for r in rows:
        name = " ".join(str(r["name"] or "").split())
        if name:
            out.append({"id": int(r["id"]), "name": name,
                        "is_director": bool(database.is_school_director(str(r["code"] or ""), name, db_path))})
    out.sort(key=lambda x: not x["is_director"])
    return out


def level_label(level: str) -> str:
    s = str(level or "").strip()
    m = re.match(r"^(ม|ป|อ)\.?\s*(\d+)", s)
    if m:
        kind = {"ม": "มัธยมศึกษาปีที่", "ป": "ประถมศึกษาปีที่", "อ": "อนุบาลปีที่"}[m.group(1)]
        return f"นักเรียนชั้น{kind} {thai_digits(m.group(2))}"
    return f"นักเรียนชั้น{s}"


def _level_order(level: str):
    m = re.match(r"^(อ|ป|ม)\.?\s*(\d+)", str(level or "").strip())
    return ("อปม".index(m.group(1)), int(m.group(2)), "") if m else (9, 0, str(level))


def students_by_level(term: str, year: str, db_path: str = DB) -> Dict[str, List[str]]:
    """{class level: [full name, ...]} of the semester's active students, levels from small to large, each class
    room after the other, in class number order (database.get_class_students already sorts that way)."""
    out: Dict[str, List[str]] = {}
    for s in database.get_class_students(term, year, "all", db_path=db_path):
        name = " ".join(str(s.get("full_name") or "").split())
        if name:
            out.setdefault(str(s.get("class_level") or "").strip(), []).append(name)
    return {k: out[k] for k in sorted(out, key=_level_order)}


def options(term: str, year: str, db_path: str = DB) -> Dict[str, Any]:
    """What the page offers to tick: the staff and the class levels (with how many students)."""
    by = students_by_level(term, year, db_path)
    return {"staff": staff(db_path),
            "levels": [{"class_level": k, "label": level_label(k), "count": len(v)} for k, v in by.items()],
            "school_place": _school_place(db_path)}


# ---------------------------------------------------------------- Word
def _rpr(size: int, bold: bool) -> Any:
    """Run properties for Thai: Word sizes and bolds Thai letters from the complex-script tags (szCs, bCs)."""
    half = int(size * 2)
    return parse_xml(f'<w:rPr {nsdecls("w")}><w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:eastAsia="{FONT}" w:cs="{FONT}"/>'
                     + ("<w:b/><w:bCs/>" if bold else "") + f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/></w:rPr>')


def _para(container, text: str, *, bold: bool = False, align=WD_ALIGN_PARAGRAPH.LEFT, size: int = SIZE,
          after: float = 0, before: float = 0, page_break: bool = False, keep_next: bool = False):
    p = container.add_paragraph() if hasattr(container, "add_paragraph") else container
    pf = p.paragraph_format
    pf.alignment = align
    pf.space_after, pf.space_before = Pt(after), Pt(before)
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    pf.page_break_before = page_break
    pf.keep_with_next = keep_next
    if text:
        r = p.add_run(text)
        r._element.insert(0, _rpr(size, bold))
    return p


def _cell(cell, text: str, *, bold: bool = False, center: bool = False) -> None:
    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    p = cell.paragraphs[0]
    _para(p, text, bold=bold, align=WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT)


def _widths(cm: List[float], total: float) -> List[float]:
    k = total / sum(cm)
    return [w * k for w in cm]


# column sets: (header, relative width, centred?)
_STAFF_COLS = [("ที่", 1.1, True), ("ชื่อ-สกุล", 5.3, False), ("ลายมือชื่อ", 3.0, True), ("เวลามา", 2.4, True),
               ("ลายมือชื่อ", 2.8, True), ("เวลากลับ", 2.6, True)]
_GUARDIAN_COLS = [("ที่", 1.2, True), ("ชื่อ-สกุล", 6.2, False), ("ชื่อผู้ปกครอง", 5.4, True), ("เบอร์โทรศัพท์", 4.4, True)]


def _table(doc, cols, names: List[str], blank_rows: int, text_width: float, number_from: int = 1) -> None:
    widths = _widths([c[1] for c in cols], text_width)
    t = doc.add_table(rows=1, cols=len(cols))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, c in enumerate(cols):
        t.columns[i].width = Cm(widths[i])
        _cell(t.rows[0].cells[i], c[0], bold=True, center=True)
    for i, name in enumerate(names + [""] * blank_rows):
        row = t.add_row()
        for j, c in enumerate(cols):
            text = ""
            if name and j == 0:
                text = thai_digits(number_from + i)
            elif name and j == 1:
                text = name
            _cell(row.cells[j], text, center=c[2])
    for row in t.rows:
        row.height = Cm(0.8)
        row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        row._tr.get_or_add_trPr().append(parse_xml(f'<w:cantSplit {nsdecls("w")}/>'))
        for j, cell in enumerate(row.cells):
            cell.width = Cm(widths[j])


def _chunks(names: List[str], per_page: int) -> List[List[str]]:
    """Pages of one list (the blank rows are added under the last page)."""
    return [names[i:i + per_page] for i in range(0, len(names), per_page)] or [[]]


def build_docx(term: str, year: str, lines: List[str], *, include_staff: bool = True,
               staff_ids: Optional[List[int]] = None, include_students: bool = True,
               levels: Optional[List[str]] = None, student_cols: str = "guardian", blank_rows: int = 2,
               landscape: bool = False, db_path: str = DB) -> bytes:
    """
    lines: the heading lines (empty ones are left out). staff_ids None = every teacher / staff member;
    levels None = every class level of the semester. Raises ValueError (Thai message) when the form would be empty.
    """
    if student_cols not in STUDENT_COLS:
        raise ValueError("เลือกแบบตารางนักเรียน: ผู้ปกครอง หรือ ลงชื่อมา-กลับ")
    blank_rows = max(0, min(int(blank_rows or 0), MAX_BLANK_ROWS))
    head = [" ".join(str(x or "").split()) for x in (lines or [])][:3]
    head = [x for x in head if x] or default_lines(year, db_path=db_path)[:2]

    sections = []      # (label, cols, names)
    if include_staff:
        people = staff(db_path)
        if staff_ids is not None:
            want = {int(i) for i in staff_ids}
            people = [p for p in people if p["id"] in want]
        if people:
            sections.append(("ข้าราชการครูและบุคลากรทางการศึกษา", _STAFF_COLS, [p["name"] for p in people]))
    if include_students:
        by = students_by_level(term, year, db_path)
        want_levels = None if levels is None else {str(x).strip() for x in levels}
        for lv, names in by.items():
            if want_levels is None or lv in want_levels:
                sections.append((level_label(lv), _STAFF_COLS if student_cols == "sign" else _GUARDIAN_COLS, names))
    if not sections:
        raise ValueError("ไม่มีรายชื่อให้ทำบัญชี: เลือกครู/บุคลากร หรือชั้นเรียนที่มีนักเรียนในภาคเรียนนี้อย่างน้อย 1 รายการ")

    doc = docx.Document()
    normal = doc.styles["Normal"].element          # paragraph marks of empty cells use this: Thai font and size too
    for old in normal.findall(qn("w:rPr")):
        normal.remove(old)
    normal.append(_rpr(SIZE, False))
    sec = doc.sections[0]
    sec.page_width, sec.page_height = (Cm(29.7), Cm(21.0)) if landscape else (Cm(21.0), Cm(29.7))
    sec.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
    sec.left_margin = sec.right_margin = Cm(1.9)
    sec.top_margin, sec.bottom_margin = Cm(1.5), Cm(1.5)
    text_width = (29.7 if landscape else 21.0) - 3.8
    doc.core_properties.title = head[0]
    doc.core_properties.author = ""

    first = True
    for label, cols, names in sections:
        pages = _chunks(names, ROWS_PER_PAGE[landscape])
        number = 1
        for pi, page_names in enumerate(pages):
            for hi, h in enumerate(head):
                _para(doc, h, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, page_break=(hi == 0 and not first),
                      after=0 if hi < len(head) - 1 else 10, keep_next=True)
            _para(doc, label, after=2, keep_next=True)
            last = pi == len(pages) - 1
            spare = min(blank_rows, max(0, PAGE_ROWS[landscape] - len(page_names))) if last else 0   # never a page of only blank rows
            _table(doc, cols, page_names, spare, text_width, number_from=number)
            number += len(page_names)
            first = False
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- PDF and file name
def to_pdf(docx_bytes: bytes) -> bytes:
    from home_visit_exporter import convert_docx_to_pdf
    with _convert_lock, tempfile.TemporaryDirectory(prefix="signsheet_") as tmp:
        src, out = Path(tmp) / "sheet.docx", Path(tmp) / "sheet.pdf"
        src.write_bytes(docx_bytes)
        convert_docx_to_pdf(str(src), str(out))
        return out.read_bytes()


def file_name(activity: str, term: str, year: str, ext: str) -> str:
    base = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(activity or "").strip())[:40].strip()
    return f"บัญชีลงเวลา{('_' + base) if base else ''}_{term}-{year}.{ext}"
