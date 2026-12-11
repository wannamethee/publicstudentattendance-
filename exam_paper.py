"""
ใบข้อสอบกระดาษ (ตัวช่วย AI > ข้อสอบที่ AI ร่าง > ดาวน์โหลดเป็น Word / PDF), asked for by the owner on 2026-12-11.

The teacher has checked the questions the AI drafted; this turns the ones they kept into a paper exam laid out like the
school's two sample papers: a header (school emblem, title, course, school, number of questions / full marks / time,
คำสั่ง, ชื่อ-นามสกุล / ห้อง / เลขที่) over a rule, then the questions in ONE or TWO columns (with or without the dividing
line), optionally inside a page frame. Many kinds in one paper are grouped into ตอนที่ 1, 2, ... with their own คำสั่ง.
A second file holds the answer key (and the worked solutions on request) for the teacher.

  * Nothing about students goes in: only the course, the school and the questions the browser sends back.
  * The questions are validated again here with exams.clean_questions (same rules as typed questions).
  * Word is built with python-docx; PDF is that file converted like every other report (sign_sheet.to_pdf:
    Word on this PC, LibreOffice on the Linux / cloud image). Nothing is stored except a short-lived in-memory
    ticket (20 min) so the page can ask for the PDF / Word / key with plain download links.
"""
import io
import math
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import docx
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt

import database
import exams
import school_logo
import school_profile
from sign_sheet import FONT, THAI_DIGITS, to_pdf  # noqa: F401  (to_pdf: the converter every report uses)

DB = "school_archive.db"
TARGET_TITLE = {"quiz": "แบบทดสอบย่อย", "midterm": "ข้อสอบกลางภาคเรียนที่", "final": "ข้อสอบปลายภาคเรียนที่"}
KIND_ORDER = ("choice", "truefalse", "match", "number", "text", "cloze", "photo")
KIND_NAME = {"choice": "ปรนัย เลือกตอบ", "truefalse": "ถูก / ผิด", "match": "จับคู่", "number": "เติมตัวเลข", "text": "เติมคำ",
             "cloze": "เติมคำในข้อความ", "photo": "เขียนตอบ แสดงวิธีทำ"}
KIND_RULE = {
    "choice": "ให้นักเรียนเลือกคำตอบที่ถูกที่สุดเพียงข้อเดียว แล้วทำเครื่องหมายกากบาท (×) ลงในกระดาษคำตอบ",
    "truefalse": "ให้นักเรียนพิจารณาข้อความแต่ละข้อ แล้วเขียนคำว่า ถูก หรือ ผิด ลงในวงเล็บหน้าข้อความ",
    "match": "ให้นักเรียนจับคู่ข้อความทางซ้ายกับตัวเลือกทางขวา โดยเขียนตัวอักษรหน้าตัวเลือกลงในวงเล็บ",
    "number": "ให้นักเรียนหาคำตอบ แล้วเขียนตัวเลขลงในช่องว่าง",
    "text": "ให้นักเรียนเติมคำหรือข้อความที่ถูกต้องลงในช่องว่าง",
    "cloze": "ให้นักเรียนเติมคำลงในช่องว่างของข้อความให้ได้ใจความสมบูรณ์",
    "photo": "ให้นักเรียนแสดงวิธีทำหรืออธิบายเหตุผลให้ชัดเจน",
}
# The same words for a paper set in English (spec["lang"] == "en"; owner 2026-12-11).
KIND_NAME_EN = {"choice": "Multiple choice", "truefalse": "True / False", "match": "Matching", "number": "Numerical answer",
                "text": "Fill in the blank", "cloze": "Fill in the blanks (passage)", "photo": "Written answer (show your work)"}
KIND_RULE_EN = {
    "choice": "Choose the one best answer and mark an X on the answer sheet.",
    "truefalse": "Read each statement and write True or False in the brackets.",
    "match": "Match each item on the left with a choice on the right by writing its letter in the brackets.",
    "number": "Work out the answer and write the number in the blank.",
    "text": "Write the correct word or phrase in the blank.",
    "cloze": "Fill in each blank so that the passage is complete and makes sense.",
    "photo": "Show your working or explain your reasoning clearly.",
}
EXAM_EN = {"quiz": "Quiz", "midterm": "Midterm Examination", "final": "Final Examination"}
_TXT = {
    "th": {"part": "ตอนที่", "directions": "คำสั่ง", "summary_head": "คำชี้แจง", "name": "ชื่อ-นามสกุล", "name_short": "ชื่อ-สกุล",
           "room": "ห้อง", "class_room": "ชั้น/ห้อง", "grade": "ชั้น", "no": "เลขที่", "score": "คะแนนที่ได้", "checker": "ผู้ตรวจ",
           "page": "หน้า ", "answer": "ตอบ", "bank": "คำที่ใช้เติม:  ", "key": " (เฉลย)", "solution": "วิธีทำ / เหตุผล: ",
           "rubric": "(ครูตรวจตามเกณฑ์)", "true": "ถูก", "false": "ผิด", "default_title": "ข้อสอบ"},
    "en": {"part": "Part", "directions": "Directions", "summary_head": "Directions", "name": "Name", "name_short": "Name",
           "room": "Class", "class_room": "Class", "grade": "Class", "no": "No.", "score": "Score", "checker": "Checked by",
           "page": "Page ", "answer": "Answer", "bank": "Word bank:  ", "key": " (Answer Key)", "solution": "Solution / reasoning: ",
           "rubric": "(marked by the teacher with the rubric)", "true": "True", "false": "False", "default_title": "Examination"},
}


def tx(lang: str, key: str) -> str:
    return _TXT["en" if lang == "en" else "th"][key]


def kind_name(kind: str, lang: str = "th") -> str:
    return (KIND_NAME_EN if lang == "en" else KIND_NAME)[kind]


def kind_rule(kind: str, lang: str = "th") -> str:
    return (KIND_RULE_EN if lang == "en" else KIND_RULE)[kind]


def _plural(n: Any, word: str) -> str:
    return f"{n} {word}" + ("" if str(n) == "1" else "s")


def count_q_text(n: int, digits: str = "thai", lang: str = "th") -> str:
    return _plural(n, "question") if lang == "en" else f"จำนวน {num(n, digits)} ข้อ"


def points_text(p: float, digits: str = "thai", lang: str = "th") -> str:
    return _plural(fmt_points(p), "point") if lang == "en" else f"{num(fmt_points(p), digits)} คะแนน"


def full_marks_text(p: float, digits: str = "thai", lang: str = "th") -> str:
    return f"Total score: {fmt_points(p)}" if lang == "en" else f"คะแนนเต็ม {num(fmt_points(p), digits)} คะแนน"
# The look of the head of the paper, picked by a click on the page (owner 2026-12-11: the head differs from school to school).
# "layout" picks the renderer: center = emblem on top and centred lines | side = emblem on the left, centred lines, a bordered
# score box on the right | box = centred lines, then a bordered table for name / class / number / scores | banner = a bordered
# box, emblem on the left, left-aligned lines | three = emblem on top, every line has a left and a right field | fields = bold
# school name, then lines of up to three fields (left / middle / right), then boxed name / class / number fields.
# A header line may hold several fields, separated by | (only banner / three / fields lay them out; the other layouts join them
# with spaces). "bold" (default True) = the lines are bold. "preset" is the set of page options that usually goes with the
# style; the page applies it and the teacher can still change every option.
HEADER_STYLES = (
    {"id": "classic", "name": "คลาสสิก", "layout": "center",
     "desc": "ตราโรงเรียนอยู่กลางบน ชื่อข้อสอบตรงกลาง มีกรอบรอบหน้ากระดาษ สองคอลัมน์มีเส้นแบ่ง",
     "preset": {"columns": 2, "divider": True, "frame": True, "logo": True, "name_line": True, "sections": True, "summary": True}},
    {"id": "summary", "name": "ตารางสรุปตอน", "layout": "center",
     "desc": "ไม่มีกรอบและเส้นแบ่ง สองคอลัมน์ มีตารางคำชี้แจงและคะแนนของแต่ละตอน",
     "preset": {"columns": 2, "divider": False, "frame": False, "logo": False, "name_line": True, "sections": True, "summary": True}},
    {"id": "side", "name": "ตราซ้าย + กล่องคะแนน", "layout": "side",
     "desc": "ตราโรงเรียนอยู่ซ้าย ชื่อข้อสอบตรงกลาง กล่องคะแนนที่ได้อยู่ขวา",
     "preset": {"columns": 2, "divider": True, "frame": False, "logo": True, "name_line": True, "sections": True, "summary": True}},
    {"id": "box", "name": "กล่องข้อมูลนักเรียน", "layout": "box",
     "desc": "ชื่อข้อสอบตรงกลาง ใต้ลงมาเป็นกล่องชื่อ-นามสกุล ชั้น เลขที่ และคะแนน มีกรอบรอบหน้า",
     "preset": {"columns": 2, "divider": True, "frame": True, "logo": True, "name_line": True, "sections": True, "summary": True}},
    {"id": "plain", "name": "เรียบ คอลัมน์เดียว", "layout": "center",
     "desc": "ไม่มีตราและกรอบ คอลัมน์เดียวเต็มหน้า เหมาะกับข้อสอบอัตนัยหรือใบงาน",
     "preset": {"columns": 1, "divider": False, "frame": False, "logo": False, "name_line": True, "sections": True, "summary": False}},
    {"id": "light", "name": "ตรากลาง ไม่มีกรอบ", "layout": "center", "bold": False,
     "desc": "ตราโรงเรียนอยู่กลางบน ข้อความตรงกลางตัวอักษรปกติ ไม่มีกรอบ ใส่ได้ถึง 5 บรรทัด เช่น ข้อสอบวิชาภาษาอังกฤษ",
     "preset": {"columns": 2, "divider": True, "frame": False, "logo": True, "name_line": True, "sections": True, "summary": False}},
    {"id": "banner", "name": "กรอบตราซ้าย ข้อความชิดซ้าย", "layout": "banner", "bold": False,
     "desc": "หัวกระดาษเป็นกรอบสี่เหลี่ยม ตราอยู่ซ้าย ข้อความชิดซ้ายหลายบรรทัด ใช้ | คั่นช่องในบรรทัดเดียวกัน",
     "preset": {"columns": 1, "divider": False, "frame": False, "logo": True, "name_line": True, "sections": True, "summary": True}},
    {"id": "three", "name": "ตรากลาง ข้อความซ้าย-ขวา", "layout": "three", "bold": False,
     "desc": "ตราอยู่กลางบน แต่ละบรรทัดมีข้อความชิดซ้ายและชิดขวา ใช้ | คั่น ใต้หัวกระดาษเป็นเส้นประ",
     "preset": {"columns": 2, "divider": False, "frame": False, "logo": True, "name_line": True, "sections": True, "summary": False}},
    {"id": "fields", "name": "ชื่อโรงเรียนหนา + ช่องกรอก", "layout": "fields",
     "desc": "ชื่อโรงเรียนตัวหนาตรงกลาง บรรทัดถัดไปแบ่งเป็น 3 ช่อง ซ้าย-กลาง-ขวา (ใช้ | คั่น) แล้วช่องกรอกชื่อ ชั้น เลขที่ ในกรอบ",
     "preset": {"columns": 1, "divider": False, "frame": False, "logo": True, "name_line": True, "sections": True, "summary": False}},
)


def header_styles() -> List[Dict[str, Any]]:
    """The styles for the page (copies, so nobody changes the list by accident)."""
    return [{**st, "preset": dict(st["preset"])} for st in HEADER_STYLES]


def _style_of(style_id: Any) -> Dict[str, Any]:
    for st in HEADER_STYLES:
        if st["id"] == style_id:
            return st
    return HEADER_STYLES[0]


def _layout_of(style_id: Any) -> str:
    return _style_of(style_id)["layout"]


def _fields(line: Any) -> List[str]:
    """The fields of a header line: the parts between | with the empty ones dropped."""
    return [x.strip() for x in str(line or "").split("|") if x.strip()]


def _flat(line: Any) -> str:
    """A header line on one piece (for the layouts that do not lay fields out): the fields joined by wide spaces."""
    return "\u00a0\u00a0\u00a0".join(_fields(line))


MAX_QUESTIONS = 200
MAX_TEXT = 4000
MAX_LINES = 5                       # title / course / school + class / number of questions, marks, time / one free line
TICKET_TTL = 20 * 60
TICKET_MAX = 40
_CTL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")      # control characters Word cannot store in a file
_BLANK = re.compile(r"\[\[(.+?)\]\]")
_tickets: Dict[str, Tuple[float, str, Dict[str, Any]]] = {}
_lock = threading.Lock()


# ---------------------------------------------------------------- small helpers
def clean_text(value: Any, limit: int = MAX_TEXT) -> str:
    return _CTL.sub("", str(value if value is not None else "")).strip()[:limit]


def _deep_clean(value: Any) -> Any:
    """Every string inside the questions without control characters (Word cannot store them)."""
    if isinstance(value, str):
        return _CTL.sub("", value)
    if isinstance(value, list):
        return [_deep_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _deep_clean(v) for k, v in value.items()}
    return value


def num(n: Any, digits: str = "thai") -> str:
    """A number as it is printed in the paper: Thai digits (๑๒๓) or Arabic (123)."""
    s = str(n)
    return s.translate(THAI_DIGITS) if digits == "thai" else s


def fmt_points(p: float) -> str:
    return "%g" % round(float(p), 2)


def question_points(q: Dict[str, Any]) -> float:
    """Raw points of a question as the AI page counts them (per statement / pair / blank for the sets)."""
    p = float(q.get("points") or 1)
    kind = q.get("type")
    if kind in ("truefalse", "match"):
        return p * max(1, len(q.get("items") or []))
    if kind == "cloze":
        return p * max(1, len(_BLANK.findall(str(q.get("text") or ""))))
    return p


def minutes_text(minutes: Any, digits: str = "thai", lang: str = "th") -> str:
    try:
        m = int(minutes or 0)
    except (TypeError, ValueError):
        return ""
    if m <= 0:
        return ""
    h, r = divmod(m, 60)
    if lang == "en":
        return " ".join(([_plural(h, "hour")] if h else []) + ([_plural(r, "minute")] if r else []))
    parts = ([f"{num(h, digits)} ชั่วโมง"] if h else []) + ([f"{num(r, digits)} นาที"] if r else [])
    return " ".join(parts)


def level_text(level: str, digits: str = "thai", lang: str = "th") -> str:
    """'ม.2' -> 'ชั้นมัธยมศึกษาปีที่ ๒' ('Grade 8 (M.2)' in English); several levels or an odd name are printed as they are."""
    if lang == "en":
        names = []
        for part in re.split(r"\s*[,/]\s*", str(level or "").strip()):
            m = re.match(r"^(ม|ป|อ)\.?\s*(\d+)$", part)
            if m:
                k = int(m.group(2))
                names.append({"ม": f"Grade {k + 6} (M.{k})", "ป": f"Grade {k} (P.{k})", "อ": f"Kindergarten {k}"}[m.group(1)])
            elif part:
                names.append(part)
        return " and ".join(names)
    out = []
    for part in re.split(r"\s*[,/]\s*", str(level or "").strip()):
        m = re.match(r"^(ม|ป|อ)\.?\s*(\d+)$", part)
        if m:
            name = {"ม": "มัธยมศึกษาปีที่", "ป": "ประถมศึกษาปีที่", "อ": "อนุบาลปีที่"}[m.group(1)]
            out.append(f"{name} {num(m.group(2), digits)}")
        elif part:
            out.append(part)
    return ("ชั้น" + " และ ".join(out)) if out else ""


def _school_name(db_path: str) -> str:
    try:
        return school_profile.full_name(db_path)
    except Exception:
        return ""


LOGO_TYPES = school_logo.LOGO_TYPES


def logo_path(db_path: str = DB) -> Optional[str]:
    """The emblem for the header: the school logo of the settings page, the same one every printed document uses
    (school_logo.py, owner 2026-12-11). None = no emblem."""
    return school_logo.path(db_path)


# ---------------------------------------------------------------- what the header says before the teacher edits it
def kinds_in(questions: List[Dict[str, Any]]) -> List[str]:
    present = {q.get("type") for q in questions}
    return [k for k in KIND_ORDER if k in present]


def default_instruction(kinds: List[str], digits: str = "thai", lang: str = "th") -> str:
    kinds = [k for k in KIND_ORDER if k in set(kinds or [])]
    if not kinds:
        return ""
    if len(kinds) == 1:
        return kind_rule(kinds[0], lang)
    if lang == "en":
        return f"This test has {len(kinds)} parts. Read the directions of each part and answer correctly."
    return f"ข้อสอบนี้มี {num(len(kinds), digits)} ตอน ให้นักเรียนอ่านคำสั่งของแต่ละตอนแล้วตอบให้ถูกต้อง"


def default_lines(*, target: str, term: str, year: str, course_code: str, course_name: str, level: str, count: int,
                  points: float, minutes: int = 0, digits: str = "thai", style: str = "classic", lang: str = "th",
                  db_path: str = DB) -> List[str]:
    """Title / course / class + school / number of questions, full marks, time (+ one free line). The styles that lay several
    fields on a line (banner / three / fields) get the same facts cut into fields separated by |. lang 'en' words every line
    in English (Arabic digits, the academic year as a CE year, grade instead of ชั้น)."""
    en = lang == "en"
    if en:
        digits = "arabic"
    t, y = num(str(term).strip(), digits), num(str(year).strip(), digits)
    code = str(course_code or "").strip()
    if code and not re.search(r"[A-Za-z]", code):
        code = num(code, digits)         # a code with Latin letters (I20202) keeps its digits
    level_s = level_text(level, digits, lang)
    school = _school_name(db_path)
    when = minutes_text(minutes, digits, lang)
    if en:
        y_ce = str(int(y) - 543) if y.isdigit() and int(y) > 2400 else y
        exam = EXAM_EN.get(target, "Examination")
        term_t, year_t = f"Semester {t}", f"Academic Year {y_ce}"
        title = f"{exam}, {term_t}, {year_t}"
        course_t = f"Course: {course_name}" if course_name else ""
        code_t = f"Course code: {code}" if code else ""
        count_t = f"Number of questions: {count}" if count else ""
        points_t = f"Total score: {fmt_points(points)}" if points else ""
        time_t = f"Time allowed: {when}" if when else ""
    else:
        exam = {"quiz": "แบบทดสอบย่อย", "midterm": "ข้อสอบกลางภาค", "final": "ข้อสอบปลายภาค"}.get(target, "ข้อสอบ")
        term_t, year_t = f"ภาคเรียนที่ {t}", f"ปีการศึกษา {y}"
        if target == "quiz":
            title = f"แบบทดสอบย่อย ภาคเรียนที่ {t} ประจำปีการศึกษา {y}"
        else:
            title = f"{TARGET_TITLE.get(target, 'ข้อสอบ')} {t} ประจำปีการศึกษา {y}"
        course_t = f"รายวิชา{course_name}".strip() if course_name else ""
        code_t = f"รหัสวิชา {code}" if code else ""
        count_t = count_q_text(count, digits) if count else ""
        points_t = full_marks_text(points, digits) if points else ""
        time_t = f"เวลา {when}" if when else ""
    # English words run together when the spaces are squeezed to one, so its lines are cut into fields with | (printed as wide spaces)
    glue, wide = (" | ", " | ") if en else (" ", "      ")
    course = glue.join(x for x in (course_t, code_t) if x)
    where = glue.join(x for x in (level_s, school) if x)
    stats = wide.join(x for x in (count_t, points_t, time_t) if x)
    lines = [title, course, where, stats]
    if style in ("banner", "three", "fields"):
        def join(*parts: str) -> str:
            return " | ".join(x for x in parts if x)

        if style == "three":
            lines = [join(exam, f"{term_t} {year_t}"), join(" ".join(x for x in (course_t, code_t) if x), level_s),
                     join(" ".join(x for x in (count_t, points_t, time_t) if x), school)]
        elif style == "fields":
            lines = [school, join(exam, term_t, year_t), join(course_t, code_t, level_s), join(count_t, points_t, time_t)]
        else:
            lines = [school, join(exam, level_s, f"{term_t} {year_t}"), join(code_t, course_t, time_t), join(count_t, points_t)]
    return lines + [""] * (MAX_LINES - len(lines))


# ---------------------------------------------------------------- the request
def normalize(raw: Dict[str, Any], db_path: str = DB) -> Dict[str, Any]:
    """Everything the file needs, checked and clamped. Raises ValueError (Thai message) on an unusable request."""
    questions = _deep_clean(exams.clean_questions(list(raw.get("questions") or [])[:MAX_QUESTIONS]))
    if not questions:
        raise ValueError("ไม่มีข้อสอบให้ทำใบข้อสอบ เลือกข้ออย่างน้อย 1 ข้อ")
    lang = "en" if str(raw.get("lang")) == "en" else "th"
    digits = "arabic" if (lang == "en" or str(raw.get("digits")) == "arabic") else "thai"        # English never prints Thai digits
    try:
        size = int(raw.get("font_size") or 16)
    except (TypeError, ValueError):
        size = 16
    kinds = kinds_in(questions)
    lines = [" ".join(clean_text(x, 300).split()) for x in list(raw.get("lines") or [])[:MAX_LINES]]
    lines += [""] * (MAX_LINES - len(lines))
    instruction = clean_text(raw.get("instruction"), 800)
    return {
        "questions": questions, "kinds": kinds, "digits": digits, "lang": lang, "font_size": max(12, min(size, 20)),
        "lines": lines, "instruction": instruction,
        "name_line": bool(raw.get("name_line", True)), "logo": bool(raw.get("logo", True)),
        "columns": 1 if int(raw.get("columns") or 2) == 1 else 2, "divider": bool(raw.get("divider", True)),
        "frame": bool(raw.get("frame", True)), "sections": bool(raw.get("sections", True)), "summary": bool(raw.get("summary", True)),
        "key_explain": bool(raw.get("key_explain", False)),
        "header_style": str(raw.get("header_style")) if str(raw.get("header_style")) in {st["id"] for st in HEADER_STYLES} else "classic",
        "target": str(raw.get("target") or "midterm"), "course_code": clean_text(raw.get("course_code"), 40),
        "term": clean_text(raw.get("term"), 8), "year": clean_text(raw.get("year"), 8),
    }


# ---------------------------------------------------------------- tickets (so the page can use plain download links)
def stash(user_code: str, spec: Dict[str, Any]) -> str:
    now = time.time()
    with _lock:
        for k in [k for k, v in _tickets.items() if v[0] < now]:
            del _tickets[k]
        while len(_tickets) >= TICKET_MAX:
            del _tickets[min(_tickets, key=lambda k: _tickets[k][0])]
        ticket = secrets.token_urlsafe(18)
        _tickets[ticket] = (now + TICKET_TTL, str(user_code), spec)
    return ticket


def fetch(ticket: str, user_code: str) -> Dict[str, Any]:
    with _lock:
        item = _tickets.get(str(ticket))
    if not item or item[0] < time.time() or item[1] != str(user_code):
        raise ValueError("ลิงก์หมดอายุแล้ว กดดาวน์โหลดอีกครั้ง")
    return item[2]


# ---------------------------------------------------------------- Word helpers
def _rpr_xml(size: float, bold: bool = False, italic: bool = False, underline: bool = False) -> str:
    half = int(round(size * 2))
    return (f'<w:rPr {nsdecls("w")}><w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}" w:eastAsia="{FONT}" w:cs="{FONT}"/>'
            + ("<w:b/><w:bCs/>" if bold else "") + ("<w:i/><w:iCs/>" if italic else "")
            + f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/>' + ('<w:u w:val="single"/>' if underline else "") + "</w:rPr>")


def _run(p, text: str, size: float, *, bold: bool = False, italic: bool = False, underline: bool = False):
    r = p.add_run(text)
    r._element.insert(0, parse_xml(_rpr_xml(size, bold, italic, underline)))
    return r


_PPR_AFTER_PBDR = ("w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct", "w:topLinePunct",
                   "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
                   "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment",
                   "w:textboxTightWrap", "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")


def _para(container, text: str = "", size: float = 16, *, bold: bool = False, italic: bool = False, underline: bool = False,
          align=WD_ALIGN_PARAGRAPH.LEFT, left: float = 0, hanging: float = 0, before: float = 0, after: float = 0,
          keep_next: bool = False, tabs: Tuple = (), rule: Any = False):
    p = container.add_paragraph()
    pf = p.paragraph_format
    pf.alignment = align
    pf.space_before, pf.space_after = Pt(before), Pt(after)
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    pf.keep_with_next = keep_next
    pf.keep_together = True
    pf.widow_control = True
    if left or hanging:
        pf.left_indent = Cm(left)
        pf.first_line_indent = Cm(-hanging) if hanging else None
    for pos, kind, leader in tabs:
        pf.tab_stops.add_tab_stop(Cm(pos), kind, leader)
    if rule:
        kind_of_line = rule if isinstance(rule, str) else "single"
        p._p.get_or_add_pPr().insert_element_before(
            parse_xml(f'<w:pBdr {nsdecls("w")}><w:bottom w:val="{kind_of_line}" w:sz="8" w:space="1" w:color="000000"/></w:pBdr>'),
            *_PPR_AFTER_PBDR)
    if text:
        _run(p, text, size, bold=bold, italic=italic, underline=underline)
    return p


def _field(p, instr: str, size: float) -> None:
    p._p.append(parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="{instr}"><w:r>{_rpr_xml(size)}<w:t>1</w:t></w:r></w:fldSimple>'))


def _frame_border(sectPr) -> None:
    for old in sectPr.findall(qn("w:pgBorders")):
        sectPr.remove(old)
    sides = "".join(f'<w:{s} w:val="single" w:sz="8" w:space="24" w:color="000000"/>' for s in ("top", "left", "bottom", "right"))
    sectPr.find(qn("w:pgMar")).addnext(parse_xml(f'<w:pgBorders {nsdecls("w")} w:offsetFrom="page">{sides}</w:pgBorders>'))


def _set_columns(sectPr, n: int, divider: bool, gap_cm: float) -> None:
    cols = sectPr.find(qn("w:cols"))
    cols.set(qn("w:num"), str(n))
    cols.set(qn("w:space"), str(int(gap_cm * 567)))
    if divider and n > 1:
        cols.set(qn("w:sep"), "1")
    elif qn("w:sep") in cols.attrib:
        del cols.attrib[qn("w:sep")]


def _small_logo(path: str, height_px: int = 360):
    """The emblem file is often a 700 KB scan; 2.3 cm high needs only ~270 px at print quality, so every Word file stays small."""
    try:
        from PIL import Image
        im = Image.open(path)
        if im.height <= height_px and Path(str(path)).suffix.lower() != ".webp":     # Word cannot place a .webp: it becomes a PNG
            return path
        if im.height > height_px:
            im = im.resize((max(1, round(im.width * height_px / im.height)), height_px), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        buf.seek(0)
        return buf
    except Exception:
        return path


class _Ctx:
    """What a question needs to know while it is written: font size, digits, width of one column."""
    def __init__(self, spec: Dict[str, Any], col_w: float):
        self.size = spec["font_size"]
        self.digits = spec["digits"]
        self.lang = spec.get("lang", "th")
        self.col_w = col_w


def _labels(q: Dict[str, Any], lang: str = "th") -> str:
    # ก ข ค ง จ unless the question says a. b. c. / 1. 2. 3. (an English paper defaults to a b c d e)
    return exams.CHOICE_LABELS.get(q.get("labels"), exams.CHOICE_LABELS["latin"] if lang == "en" else exams.THAI_LETTERS)


def _match_letters(q: Dict[str, Any], lang: str = "th") -> str:
    if lang == "en":
        return exams.MATCH_LETTERS["latin"]
    return exams.MATCH_LETTERS.get(q.get("letters"), exams.MATCH_LETTERS["thai"])


_NO_WIDTH = re.compile("[ัิ-ฺ็-๎]")      # Thai vowel / tone marks sit on a letter and take no room


def _choices_per_line(choices: List[str], ctx: _Ctx) -> int:
    """1, 2 or 4 choices on a line: only when every choice is short enough that it cannot run into the next one."""
    if len(choices) < 4 or any("\n" in c for c in choices):
        return 1
    widest = max(len(_NO_WIDTH.sub("", c)) for c in choices) * 0.31 * ctx.size / 16 + 1.2      # text + its label and a gap
    for per in (4, 2):
        if len(choices) % per == 0 and widest <= (ctx.col_w - 1.0) / per:
            return per
    return 1


def _pts_suffix(q: Dict[str, Any], ctx: _Ctx) -> str:
    pts = question_points(q)
    return f" ({points_text(pts, ctx.digits, ctx.lang)})" if abs(pts - 1) > 1e-9 else ""


def _stem(doc, n: int, q: Dict[str, Any], ctx: _Ctx, text: Optional[str] = None, keep_next: bool = True):
    """'1.<tab>question' with the number hanging out to the left, so a long question wraps under its own text."""
    return _para(doc, f"{num(n, ctx.digits)}.\t{clean_text(text if text is not None else q.get('q'))}{_pts_suffix(q, ctx)}", ctx.size,
                 left=0.9, hanging=0.9, before=5, keep_next=keep_next)


def _dots(doc, ctx: _Ctx, label: str = "", tail: str = "", left: float = 0.9, keep_next: bool = False, before: float = 2):
    """'label ............ tail' filling the width of the column with a dotted leader."""
    return _para(doc, f"{label}\t{tail}", ctx.size, left=left, before=before, keep_next=keep_next,
                 tabs=((ctx.col_w - 0.05, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS),))


def _write_question(doc, n: int, q: Dict[str, Any], ctx: _Ctx) -> None:
    kind = q["type"]
    if kind == "choice":
        letters = _labels(q, ctx.lang)
        _stem(doc, n, q, ctx)
        cs = [clean_text(c, 600) for c in q["choices"]]
        per = _choices_per_line(cs, ctx)
        if per == 1:
            for i, c in enumerate(cs):
                lab = letters[i] if i < len(letters) else str(i + 1)
                _para(doc, f"{lab}.\t{c}", ctx.size, left=1.8, hanging=0.8, keep_next=i < len(cs) - 1)
        else:                                       # short choices side by side: ก. 12  ข. 13 / ค. 11  ง. 14
            slot = (ctx.col_w - 1.0) / per
            tabs = ((1.8, WD_TAB_ALIGNMENT.LEFT, WD_TAB_LEADER.SPACES),) + tuple(
                (pos, WD_TAB_ALIGNMENT.LEFT, WD_TAB_LEADER.SPACES) for k in range(1, per) for pos in (1.0 + k * slot, 1.8 + k * slot))
            rows = [cs[i:i + per] for i in range(0, len(cs), per)]
            for r, row in enumerate(rows):
                text = "\t".join(f"{letters[r * per + k] if r * per + k < len(letters) else r * per + k + 1}.\t{c}" for k, c in enumerate(row))
                _para(doc, text, ctx.size, left=1.0, hanging=0, keep_next=r < len(rows) - 1, tabs=tabs)
    elif kind == "number":
        _stem(doc, n, q, ctx)
        _dots(doc, ctx, tx(ctx.lang, "answer"), clean_text(q.get("unit"), 40))
    elif kind == "text":
        _stem(doc, n, q, ctx)
        _dots(doc, ctx, tx(ctx.lang, "answer"))
    elif kind == "truefalse":
        _stem(doc, n, q, ctx)
        items = q["items"]
        for i, it in enumerate(items):
            _para(doc, f"(……….)\t{clean_text(it.get('text'), 600)}", ctx.size, left=2.6, hanging=1.7, keep_next=i < len(items) - 1)
    elif kind == "match":
        _stem(doc, n, q, ctx)
        letters = _match_letters(q, ctx.lang)
        indent = 0.9                                  # the table starts under the question's text, not under its number
        left_w = (ctx.col_w - indent) * 0.50
        t = doc.add_table(rows=1, cols=2)
        t.alignment = WD_TABLE_ALIGNMENT.LEFT
        t.autofit = False
        t._tbl.tblPr.insert_element_before(parse_xml(f'<w:tblInd {nsdecls("w")} w:w="{int(indent * 567)}" w:type="dxa"/>'),
                                           "w:tblBorders", "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription")
        widths = (left_w, ctx.col_w - indent - left_w)
        for j, w in enumerate(widths):
            t.columns[j].width = Cm(w)
            t.rows[0].cells[j].width = Cm(w)
        lcell, rcell = t.rows[0].cells
        for i, it in enumerate(q["items"]):
            p = lcell.paragraphs[0] if i == 0 else lcell.add_paragraph()
            _fill(p, f"(……)\t{num(i + 1, ctx.digits)}. {clean_text(it.get('text'), 400)}", ctx.size, left=2.1, hanging=2.1)
        for i, o in enumerate(q["options"]):
            p = rcell.paragraphs[0] if i == 0 else rcell.add_paragraph()
            lab = letters[i] if i < len(letters) else str(i + 1)
            _fill(p, f"{lab}.\t{clean_text(o.get('text'), 400)}", ctx.size, left=0.9, hanging=0.9)
        t._tbl.tblPr.insert_element_before(
            parse_xml(f'<w:tblCellMar {nsdecls("w")}><w:left w:w="40" w:type="dxa"/><w:right w:w="40" w:type="dxa"/></w:tblCellMar>'),
            "w:tblLook", "w:tblCaption", "w:tblDescription")
        t.rows[0]._tr.get_or_add_trPr().append(parse_xml(f'<w:cantSplit {nsdecls("w")}/>'))
    elif kind == "cloze":
        counter = [0]

        def blank(_m):
            counter[0] += 1
            return f"({num(counter[0], ctx.digits)}) ………………"
        _stem(doc, n, q, ctx)
        _para(doc, _BLANK.sub(blank, clean_text(q.get("text"))), ctx.size, left=0.9, keep_next=bool(q.get("bank")))
        if q.get("bank"):
            _para(doc, tx(ctx.lang, "bank") + "  •  ".join(clean_text(w, 80) for w in q["bank"]), ctx.size - 1, italic=True, left=0.9, before=2)
    else:                                               # photo = written answer
        lines = int(max(2, min(8, round(question_points(q)))))
        _stem(doc, n, q, ctx)
        for i in range(lines):
            _dots(doc, ctx, "", "", keep_next=i < lines - 1, before=6)


def _summary_table(doc, groups: List[Tuple[str, List[Dict[str, Any]]]], spec: Dict[str, Any], text_w: float) -> None:
    """Like the second sample paper: คำชี้แจง / ตอนที่ ... with the number of questions and the marks of each part,
    between two rules."""
    digits, size, lang = spec["digits"], spec["font_size"], spec.get("lang", "th")
    total = sum(question_points(q) for _, qs in groups for q in qs)
    parts = f"This test has {len(groups)} parts" if lang == "en" else f"ข้อสอบแบ่งออกเป็น {num(len(groups), digits)} ตอน"
    rows = [(tx(lang, "summary_head"), parts, "", full_marks_text(total, digits, lang))]
    for i, (kind, qs) in enumerate(groups, start=1):
        pts = sum(question_points(q) for q in qs)
        pts_cell = points_text(pts, digits, lang) if lang == "en" else f"คะแนน {num(fmt_points(pts), digits)} คะแนน"
        rows.append((f"{tx(lang, 'part')} {num(i, digits)}", kind_name(kind, lang), count_q_text(len(qs), digits, lang), pts_cell))
    widths = [2.4, text_w - 2.4 - 3.4 - 4.4, 3.4, 4.4]
    t = doc.add_table(rows=len(rows), cols=4)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    t._tbl.tblPr.insert_element_before(
        parse_xml(f'<w:tblBorders {nsdecls("w")}><w:top w:val="single" w:sz="8" w:space="0" w:color="000000"/>'
                  f'<w:bottom w:val="single" w:sz="8" w:space="0" w:color="000000"/></w:tblBorders>'),
        "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription")
    for i, row in enumerate(rows):
        t.rows[i]._tr.get_or_add_trPr().append(parse_xml(f'<w:cantSplit {nsdecls("w")}/>'))
        for j, text in enumerate(row):
            cell = t.rows[i].cells[j]
            cell.width = Cm(widths[j])
            _fill(cell.paragraphs[0], text, size, bold=(j == 0 and i == 0))
    for j, w in enumerate(widths):
        t.columns[j].width = Cm(w)


def _fill(p, text: str, size: float, *, left: float = 0, hanging: float = 0, bold: bool = False) -> None:
    pf = p.paragraph_format
    pf.space_before = pf.space_after = Pt(0)
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    if left or hanging:
        pf.left_indent = Cm(left)
        pf.first_line_indent = Cm(-hanging)
    _run(p, text, size, bold=bold)


# ---------------------------------------------------------------- the key
def answer_text(q: Dict[str, Any], digits: str = "thai", lang: str = "th") -> str:
    kind = q["type"]
    if kind == "choice":
        letters = _labels(q, lang)
        i = int(q["answer"])
        lab = letters[i] if i < len(letters) else str(i + 1)
        return f"{lab}. {clean_text(q['choices'][i], 300)}"
    if kind == "number":
        tol = q.get("tolerance") or 0
        return " ".join(x for x in (str(q.get("answer")), clean_text(q.get("unit"), 40), f"(±{tol})" if tol else "") if x)
    if kind == "text":
        return " / ".join(clean_text(a, 200) for a in (q.get("answer") or []))
    if kind == "truefalse":
        return "   ".join(f"{num(i + 1, digits)}) {tx(lang, 'true') if it.get('answer') else tx(lang, 'false')}" for i, it in enumerate(q["items"]))
    if kind == "match":
        letters = _match_letters(q, lang)
        out = []
        for i, it in enumerate(q["items"]):
            a = int(it.get("answer") or 0)
            out.append(f"{num(i + 1, digits)} → {letters[a] if a < len(letters) else a + 1}")
        return "   ".join(out)
    if kind == "cloze":
        blanks = exams.cloze_blanks(str(q.get("text") or ""))
        return "   ".join(f"({num(i + 1, digits)}) {clean_text((b or [''])[0], 120)}" for i, b in enumerate(blanks))
    return clean_text(q.get("guide"), 1200) or tx(lang, "rubric")


# ---------------------------------------------------------------- the file
def _cell_border(cell, sz: int = 8) -> None:
    sides = "".join(f'<w:{side} w:val="single" w:sz="{sz}" w:space="0" w:color="000000"/>' for side in ("top", "left", "bottom", "right"))
    cell._tc.get_or_add_tcPr().insert_element_before(
        parse_xml(f'<w:tcBorders {nsdecls("w")}>{sides}</w:tcBorders>'),
        "w:shd", "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")


def _head_side(doc, spec: Dict[str, Any], part: str, head_lines: List[str], path: Optional[str], text_w: float, total: float) -> None:
    """Emblem on the left, the title lines centred, a bordered score box on the right (the paper only, not the key)."""
    size, digits, center = spec["font_size"], spec["digits"], WD_ALIGN_PARAGRAPH.CENTER
    widths: List[Optional[float]] = ([2.9] if path else []) + [None] + ([3.6] if part == "paper" else [])
    widths[widths.index(None)] = text_w - sum(w for w in widths if w)
    t = doc.add_table(rows=1, cols=len(widths))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    cells = t.rows[0].cells
    for j, (c, w) in enumerate(zip(cells, widths)):
        c.width = Cm(w)
        c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        t.columns[j].width = Cm(w)
    k = 0
    if path:
        p = cells[0].paragraphs[0]
        p.alignment = center
        p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(0)
        try:
            p.add_run().add_picture(_small_logo(path), height=Cm(2.3))
        except Exception:
            pass
        k = 1
    for j, text in enumerate(head_lines):
        p = cells[k].paragraphs[0] if j == 0 else cells[k].add_paragraph()
        _fill(p, _flat(text), size + (2 if j == 0 else 1), bold=True)
        p.alignment = center
    if part == "paper":
        box = cells[k + 1]
        _cell_border(box)
        first = box.paragraphs[0]
        _fill(first, tx(spec.get("lang", "th"), "score"), size, bold=True)
        first.alignment = center
        gap = box.add_paragraph()
        _fill(gap, "\u00a0", size + 6)
        last = box.add_paragraph()
        _fill(last, f"..........  /  {num(fmt_points(total), digits)}", size)
        last.alignment = center


def _student_box(doc, spec: Dict[str, Any], text_w: float, total: float) -> None:
    """A bordered 2 x 3 table: ชื่อ-นามสกุล / ชั้น / เลขที่, then the full marks / คะแนนที่ได้ / ผู้ตรวจ with dotted lines to write on."""
    size, digits, lang = spec["font_size"], spec["digits"], spec.get("lang", "th")
    widths = [text_w * 0.5, text_w * 0.25, text_w * 0.25]
    rows = [[(tx(lang, "name"), True), (tx(lang, "grade"), True), (tx(lang, "no"), True)],
            [(full_marks_text(total, digits, lang), False), (tx(lang, "score"), True), (tx(lang, "checker"), True)]]
    t = doc.add_table(rows=2, cols=3)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, row in enumerate(rows):
        t.rows[i].height = Cm(1.0)
        for j, (label, dots) in enumerate(row):
            cell = t.rows[i].cells[j]
            cell.width = Cm(widths[j])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _cell_border(cell)
            p = cell.paragraphs[0]
            _fill(p, label + ("\t" if dots else ""), size, bold=True)
            if dots:
                p.paragraph_format.tab_stops.add_tab_stop(Cm(widths[j] - 0.45), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    for j, w in enumerate(widths):
        t.columns[j].width = Cm(w)


def _spread_tabs(fields: List[str], width: float) -> List[float]:
    """Left tab stops (cm) that give every field a share of the line that follows its text length."""
    weights = [len(f) + 3 for f in fields]
    total, acc, out = sum(weights), 0, []
    for w in weights[:-1]:
        acc += w
        out.append(width * acc / total)
    return out


def _field_paragraph(container, fields: List[str], size: float, width: float, *, mode: str, bold: bool, before: float = 0,
                     after: float = 1):
    """One header line made of several fields. mode 'ends' = left / middle / right (a line of 2 fields = left and right),
    'spread' = every field starts where its share of the width begins."""
    if len(fields) == 1:
        return _para(container, fields[0], size, bold=bold, before=before, after=after, keep_next=True)
    if mode == "ends" and len(fields) <= 3:
        tabs = [(width, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.SPACES)]
        if len(fields) == 3:
            tabs.insert(0, (width / 2, WD_TAB_ALIGNMENT.CENTER, WD_TAB_LEADER.SPACES))
    else:
        tabs = [(pos, WD_TAB_ALIGNMENT.LEFT, WD_TAB_LEADER.SPACES) for pos in _spread_tabs(fields, width)]
    return _para(container, "\t".join(fields), size, bold=bold, before=before, after=after, keep_next=True, tabs=tuple(tabs))


def _head_banner(doc, spec: Dict[str, Any], head_lines: List[str], path: Optional[str], text_w: float) -> None:
    """A bordered box: the emblem in a cell on the left, the lines left-aligned in the cell on the right."""
    size, center = spec["font_size"], WD_ALIGN_PARAGRAPH.CENTER
    widths: List[Optional[float]] = ([2.9] if path else []) + [None]
    widths[-1] = text_w - sum(w for w in widths if w)
    t = doc.add_table(rows=1, cols=len(widths))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    cells = t.rows[0].cells
    for j, (c, w) in enumerate(zip(cells, widths)):
        c.width = Cm(w)
        c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _cell_border(c)
        t.columns[j].width = Cm(w)
    if path:
        p = cells[0].paragraphs[0]
        p.alignment = center
        p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(0)
        try:
            p.add_run().add_picture(_small_logo(path), height=Cm(2.4))
        except Exception:
            pass
    body = cells[-1]
    empty = body.paragraphs[0]
    for i, text in enumerate(head_lines):
        _field_paragraph(body, _fields(text), size + 1, widths[-1] - 0.4, mode="spread", bold=False,
                         before=3 if i == 0 else 0, after=3 if i == len(head_lines) - 1 else 1)
    body._tc.remove(empty._p)


def _name_fields(doc, spec: Dict[str, Any], text_w: float) -> None:
    """ชื่อ-สกุล / ชั้น-ห้อง / เลขที่, each with an empty bordered box to write in, on one row."""
    size, lang = spec["font_size"], spec.get("lang", "th")
    labels = [tx(lang, "name_short"), "", tx(lang, "class_room"), "", tx(lang, "no"), ""]
    widths = [text_w * f for f in (0.14, 0.34, 0.14, 0.17, 0.09, 0.12)]
    t = doc.add_table(rows=1, cols=6)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    t.rows[0].height = Cm(0.9)
    for j, w in enumerate(widths):
        cell = t.rows[0].cells[j]
        cell.width = Cm(w)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        if labels[j]:
            _fill(cell.paragraphs[0], labels[j], size, bold=True)
        else:
            _cell_border(cell)
        t.columns[j].width = Cm(w)


def _grouped(spec: Dict[str, Any]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    return [(k, [q for q in spec["questions"] if q["type"] == k]) for k in spec["kinds"]]


def build_docx(spec: Dict[str, Any], part: str = "paper", db_path: str = DB) -> bytes:
    """part = 'paper' (for the students) or 'key' (answers for the teacher)."""
    if part not in ("paper", "key"):
        raise ValueError("เลือกใบข้อสอบหรือเฉลย")
    size = spec["font_size"]
    two = spec["columns"] == 2
    margin_lr = 1.8
    page_w = 21.0
    text_w = page_w - 2 * margin_lr
    gap = 0.9
    col_w = (text_w - gap) / 2 if two else text_w
    ctx = _Ctx(spec, col_w)
    lang = ctx.lang
    lines = list(spec["lines"]) + [""] * MAX_LINES
    if not any(_fields(x) for x in lines):
        raise ValueError("ใส่หัวกระดาษอย่างน้อย 1 บรรทัด")

    doc = docx.Document()
    normal = doc.styles["Normal"].element
    for old in normal.findall(qn("w:rPr")):
        normal.remove(old)
    normal.append(parse_xml(_rpr_xml(size)))
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(margin_lr)
    sec.top_margin, sec.bottom_margin = Cm(1.6), Cm(1.6)
    sec.footer_distance = Cm(0.9)
    doc.core_properties.title = " ".join(_fields(lines[0])) or tx(lang, "default_title")
    doc.core_properties.author = ""

    foot = sec.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(foot, tx(lang, "page"), 12)
    _field(foot, "PAGE", 12)
    _run(foot, " / ", 12)
    _field(foot, "NUMPAGES", 12)

    # ---- header
    center = WD_ALIGN_PARAGRAPH.CENTER
    style = _style_of(spec.get("header_style"))
    layout, bold = style["layout"], style.get("bold", True)
    path = logo_path(db_path) if spec["logo"] else None
    head_lines = [x for x in lines[:MAX_LINES] if _fields(x)]
    if part == "key":
        first = _fields(head_lines[0])
        first[0] += tx(lang, "key")
        head_lines[0] = " | ".join(first)
    groups = _grouped(spec)
    multi = len(groups) > 1 and spec["sections"]
    total = sum(question_points(q) for _, qs in groups for q in qs)

    def student_block() -> None:
        if part != "paper" or not spec["name_line"]:
            return
        if layout == "box":
            _para(doc, "", 4, keep_next=True)
            _student_box(doc, spec, text_w, total)
        elif layout == "fields":
            _para(doc, "", 4, keep_next=True)
            _name_fields(doc, spec, text_w)
        else:
            # each label is followed by a tab that draws its dotted line up to the next tab stop
            w = text_w
            _para(doc, f"{tx(lang, 'name')}\t {tx(lang, 'room')}\t {tx(lang, 'no')}\t", size, bold=True, before=8, keep_next=True,
                  tabs=((w * 0.62, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS), (w * 0.83, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS),
                        (w, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)))

    if layout == "side":
        _head_side(doc, spec, part, head_lines, path, text_w, total)
    elif layout == "banner":
        _head_banner(doc, spec, head_lines, path, text_w)
    else:
        if path:
            p = _para(doc, "", size, align=center, after=2)
            try:
                p.add_run().add_picture(_small_logo(path), height=Cm(1.9 if layout == "fields" else 2.3))
            except Exception:
                pass
        for i, text in enumerate(head_lines):
            if layout == "three" or (layout == "fields" and i > 0):
                _field_paragraph(doc, _fields(text), size + 1, text_w, mode="ends", bold=bold)
            else:
                _para(doc, _flat(text), size + (3 if i == 0 and bold else 1), bold=bold, align=center, after=1, keep_next=True)
    if part == "paper":
        if layout == "fields":
            student_block()
        ins = spec["instruction"] if spec["instruction"] else default_instruction(spec["kinds"], spec["digits"], lang)
        if ins:
            p = _para(doc, "", size, before=6, keep_next=True)
            _run(p, tx(lang, "directions"), size, bold=True, underline=True)
            _run(p, ": " + ins, size)
        if multi and spec["summary"]:
            _para(doc, "", 4, keep_next=True)
            _summary_table(doc, groups, spec, text_w)
        if layout != "fields":
            student_block()
    _para(doc, "", 6, rule="dashed" if layout == "three" else True, after=4)

    body_sec = doc.add_section(WD_SECTION.CONTINUOUS) if two else sec
    if two:
        _set_columns(body_sec._sectPr, 2, spec["divider"], gap)
    for s in doc.sections:
        if spec["frame"]:
            _frame_border(s._sectPr)

    # ---- questions or key
    n = 0
    for gi, (kind, qs) in enumerate(groups, start=1):
        if multi:
            pts = sum(question_points(q) for q in qs)
            if lang == "en":
                stat = f"{count_q_text(len(qs), 'arabic', lang)}, {points_text(pts, 'arabic', lang)}"
            else:
                stat = f"{num(len(qs), spec['digits'])} ข้อ {num(fmt_points(pts), spec['digits'])} คะแนน"
            _para(doc, f"{tx(lang, 'part')} {num(gi, spec['digits'])}  {kind_name(kind, lang)}  ({stat})", size, bold=True, before=8, keep_next=True)
            if part == "paper":
                _para(doc, kind_rule(kind, lang), size - 1, italic=True, after=1, keep_next=True)
        for q in qs:
            n += 1
            if part == "paper":
                _write_question(doc, n, q, ctx)
            else:
                _para(doc, f"{num(n, spec['digits'])}.\t{answer_text(q, spec['digits'], lang)}", size, left=0.9, hanging=0.9, before=4,
                      keep_next=bool(spec["key_explain"] and q.get("explain")))
                if spec["key_explain"] and q.get("explain"):
                    _para(doc, tx(lang, "solution") + clean_text(q["explain"], 1500), size - 1.5, italic=True, left=0.9)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def file_name(spec: Dict[str, Any], part: str, ext: str) -> str:
    code = re.sub(r'[\\/:*?"<>|\r\n\t ]+', "", str(spec.get("course_code") or ""))[:20]
    if spec.get("lang") == "en":
        what = {"quiz": "Quiz", "midterm": "Midterm", "final": "Final"}.get(spec.get("target"), "Exam")
        return f"{'AnswerKey_' if part == 'key' else ''}{what}_{code}_{spec.get('term')}-{spec.get('year')}.{ext}".replace("__", "_")
    what = {"quiz": "แบบทดสอบ", "midterm": "ข้อสอบกลางภาค", "final": "ข้อสอบปลายภาค"}.get(spec.get("target"), "ข้อสอบ")
    return f"{'เฉลย' if part == 'key' else ''}{what}_{code}_{spec.get('term')}-{spec.get('year')}.{ext}".replace("__", "_")
