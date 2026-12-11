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
from docx.enum.table import WD_TABLE_ALIGNMENT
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
MAX_QUESTIONS = 200
MAX_TEXT = 4000
MAX_LINES = 4                       # title / course / school + class / number of questions, marks, time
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


def minutes_text(minutes: Any, digits: str = "thai") -> str:
    try:
        m = int(minutes or 0)
    except (TypeError, ValueError):
        return ""
    if m <= 0:
        return ""
    h, r = divmod(m, 60)
    parts = ([f"{num(h, digits)} ชั่วโมง"] if h else []) + ([f"{num(r, digits)} นาที"] if r else [])
    return " ".join(parts)


def level_text(level: str, digits: str = "thai") -> str:
    """'ม.2' -> 'ชั้นมัธยมศึกษาปีที่ ๒'; several levels or an odd name are printed as they are."""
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


def default_instruction(kinds: List[str], digits: str = "thai") -> str:
    kinds = [k for k in KIND_ORDER if k in set(kinds or [])]
    if not kinds:
        return ""
    if len(kinds) == 1:
        return KIND_RULE[kinds[0]]
    return f"ข้อสอบนี้มี {num(len(kinds), digits)} ตอน ให้นักเรียนอ่านคำสั่งของแต่ละตอนแล้วตอบให้ถูกต้อง"


def default_lines(*, target: str, term: str, year: str, course_code: str, course_name: str, level: str, count: int,
                  points: float, minutes: int = 0, digits: str = "thai", db_path: str = DB) -> List[str]:
    """Title / course / class + school / number of questions, full marks, time."""
    t, y = num(str(term).strip(), digits), num(str(year).strip(), digits)
    if target == "quiz":
        title = f"แบบทดสอบย่อย ภาคเรียนที่ {t} ประจำปีการศึกษา {y}"
    else:
        title = f"{TARGET_TITLE.get(target, 'ข้อสอบ')} {t} ประจำปีการศึกษา {y}"
    code = str(course_code or "").strip()
    if code and not re.search(r"[A-Za-z]", code):
        code = num(code, digits)         # a code with Latin letters (I20202) keeps its digits
    course = " ".join(x for x in (f"รายวิชา{course_name}".strip() if course_name else "", f"รหัสวิชา {code}" if code else "") if x)
    where = " ".join(x for x in (level_text(level, digits), _school_name(db_path)) if x)
    when = minutes_text(minutes, digits)
    stats = "      ".join(x for x in (f"จำนวน {num(count, digits)} ข้อ" if count else "",
                                     f"คะแนนเต็ม {num(fmt_points(points), digits)} คะแนน" if points else "",
                                     f"เวลา {when}" if when else "") if x)
    return [title, course, where, stats]


# ---------------------------------------------------------------- the request
def normalize(raw: Dict[str, Any], db_path: str = DB) -> Dict[str, Any]:
    """Everything the file needs, checked and clamped. Raises ValueError (Thai message) on an unusable request."""
    questions = _deep_clean(exams.clean_questions(list(raw.get("questions") or [])[:MAX_QUESTIONS]))
    if not questions:
        raise ValueError("ไม่มีข้อสอบให้ทำใบข้อสอบ เลือกข้ออย่างน้อย 1 ข้อ")
    digits = "arabic" if str(raw.get("digits")) == "arabic" else "thai"
    try:
        size = int(raw.get("font_size") or 16)
    except (TypeError, ValueError):
        size = 16
    kinds = kinds_in(questions)
    lines = [" ".join(clean_text(x, 300).split()) for x in list(raw.get("lines") or [])[:MAX_LINES]]
    lines += [""] * (MAX_LINES - len(lines))
    instruction = clean_text(raw.get("instruction"), 800)
    return {
        "questions": questions, "kinds": kinds, "digits": digits, "font_size": max(12, min(size, 20)),
        "lines": lines, "instruction": instruction,
        "name_line": bool(raw.get("name_line", True)), "logo": bool(raw.get("logo", True)),
        "columns": 1 if int(raw.get("columns") or 2) == 1 else 2, "divider": bool(raw.get("divider", True)),
        "frame": bool(raw.get("frame", True)), "sections": bool(raw.get("sections", True)), "summary": bool(raw.get("summary", True)),
        "key_explain": bool(raw.get("key_explain", False)),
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
          keep_next: bool = False, tabs: Tuple = (), rule: bool = False):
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
        p._p.get_or_add_pPr().insert_element_before(
            parse_xml(f'<w:pBdr {nsdecls("w")}><w:bottom w:val="single" w:sz="8" w:space="1" w:color="000000"/></w:pBdr>'),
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
        self.col_w = col_w


def _labels(q: Dict[str, Any]) -> str:
    return exams.CHOICE_LABELS.get(q.get("labels"), exams.THAI_LETTERS)      # ก ข ค ง จ unless the question says a. b. c. / 1. 2. 3.


def _match_letters(q: Dict[str, Any]) -> str:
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
    return f" ({num(fmt_points(pts), ctx.digits)} คะแนน)" if abs(pts - 1) > 1e-9 else ""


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
        letters = _labels(q)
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
        _dots(doc, ctx, "ตอบ", clean_text(q.get("unit"), 40))
    elif kind == "text":
        _stem(doc, n, q, ctx)
        _dots(doc, ctx, "ตอบ")
    elif kind == "truefalse":
        _stem(doc, n, q, ctx)
        items = q["items"]
        for i, it in enumerate(items):
            _para(doc, f"(……….)\t{clean_text(it.get('text'), 600)}", ctx.size, left=2.6, hanging=1.7, keep_next=i < len(items) - 1)
    elif kind == "match":
        _stem(doc, n, q, ctx)
        letters = _match_letters(q)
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
            _para(doc, "คำที่ใช้เติม:  " + "  •  ".join(clean_text(w, 80) for w in q["bank"]), ctx.size - 1, italic=True, left=0.9, before=2)
    else:                                               # photo = written answer
        lines = int(max(2, min(8, round(question_points(q)))))
        _stem(doc, n, q, ctx)
        for i in range(lines):
            _dots(doc, ctx, "", "", keep_next=i < lines - 1, before=6)


def _summary_table(doc, groups: List[Tuple[str, List[Dict[str, Any]]]], spec: Dict[str, Any], text_w: float) -> None:
    """Like the second sample paper: คำชี้แจง / ตอนที่ ... with the number of questions and the marks of each part,
    between two rules."""
    digits, size = spec["digits"], spec["font_size"]
    total = sum(question_points(q) for _, qs in groups for q in qs)
    rows = [("คำชี้แจง", f"ข้อสอบแบ่งออกเป็น {num(len(groups), digits)} ตอน", "", f"คะแนนเต็ม {num(fmt_points(total), digits)} คะแนน")]
    for i, (kind, qs) in enumerate(groups, start=1):
        pts = sum(question_points(q) for q in qs)
        rows.append((f"ตอนที่ {num(i, digits)}", KIND_NAME[kind], f"จำนวน {num(len(qs), digits)} ข้อ", f"คะแนน {num(fmt_points(pts), digits)} คะแนน"))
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
def answer_text(q: Dict[str, Any], digits: str = "thai") -> str:
    kind = q["type"]
    if kind == "choice":
        letters = _labels(q)
        i = int(q["answer"])
        lab = letters[i] if i < len(letters) else str(i + 1)
        return f"{lab}. {clean_text(q['choices'][i], 300)}"
    if kind == "number":
        tol = q.get("tolerance") or 0
        return " ".join(x for x in (str(q.get("answer")), clean_text(q.get("unit"), 40), f"(±{tol})" if tol else "") if x)
    if kind == "text":
        return " / ".join(clean_text(a, 200) for a in (q.get("answer") or []))
    if kind == "truefalse":
        return "   ".join(f"{num(i + 1, digits)}) {'ถูก' if it.get('answer') else 'ผิด'}" for i, it in enumerate(q["items"]))
    if kind == "match":
        letters = _match_letters(q)
        out = []
        for i, it in enumerate(q["items"]):
            a = int(it.get("answer") or 0)
            out.append(f"{num(i + 1, digits)} → {letters[a] if a < len(letters) else a + 1}")
        return "   ".join(out)
    if kind == "cloze":
        blanks = exams.cloze_blanks(str(q.get("text") or ""))
        return "   ".join(f"({num(i + 1, digits)}) {clean_text((b or [''])[0], 120)}" for i, b in enumerate(blanks))
    return clean_text(q.get("guide"), 1200) or "(ครูตรวจตามเกณฑ์)"


# ---------------------------------------------------------------- the file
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
    lines = list(spec["lines"]) + [""] * MAX_LINES
    if not any(lines):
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
    doc.core_properties.title = lines[0] or "ข้อสอบ"
    doc.core_properties.author = ""

    foot = sec.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _run(foot, "หน้า ", 12)
    _field(foot, "PAGE", 12)
    _run(foot, " / ", 12)
    _field(foot, "NUMPAGES", 12)

    # ---- header
    center = WD_ALIGN_PARAGRAPH.CENTER
    path = logo_path(db_path) if spec["logo"] else None
    if path:
        p = _para(doc, "", size, align=center, after=2)
        try:
            p.add_run().add_picture(_small_logo(path), height=Cm(2.3))
        except Exception:
            pass
    head_lines = [x for x in lines[:MAX_LINES] if x]
    if part == "key":
        head_lines[0] = head_lines[0] + " (เฉลย)"
    for i, text in enumerate(head_lines):
        _para(doc, text, size + (3 if i == 0 else 1), bold=True, align=center, after=1, keep_next=True)
    groups = _grouped(spec)
    multi = len(groups) > 1 and spec["sections"]
    if part == "paper":
        ins = spec["instruction"] if spec["instruction"] else default_instruction(spec["kinds"], spec["digits"])
        if ins:
            p = _para(doc, "", size, before=6, keep_next=True)
            _run(p, "คำสั่ง", size, bold=True, underline=True)
            _run(p, ": " + ins, size)
        if multi and spec["summary"]:
            _para(doc, "", 4, keep_next=True)
            _summary_table(doc, groups, spec, text_w)
        if spec["name_line"]:
            # each label is followed by a tab that draws its dotted line up to the next tab stop
            w = text_w
            _para(doc, "ชื่อ-นามสกุล\t ห้อง\t เลขที่\t", size, bold=True, before=8, keep_next=True,
                  tabs=((w * 0.62, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS), (w * 0.83, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS),
                        (w, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)))
    _para(doc, "", 6, rule=True, after=4)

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
            _para(doc, f"ตอนที่ {num(gi, spec['digits'])}  {KIND_NAME[kind]}  ({num(len(qs), spec['digits'])} ข้อ "
                       f"{num(fmt_points(pts), spec['digits'])} คะแนน)", size, bold=True, before=8, keep_next=True)
            if part == "paper":
                _para(doc, KIND_RULE[kind], size - 1, italic=True, after=1, keep_next=True)
        for q in qs:
            n += 1
            if part == "paper":
                _write_question(doc, n, q, ctx)
            else:
                _para(doc, f"{num(n, spec['digits'])}.\t{answer_text(q, spec['digits'])}", size, left=0.9, hanging=0.9, before=4,
                      keep_next=bool(spec["key_explain"] and q.get("explain")))
                if spec["key_explain"] and q.get("explain"):
                    _para(doc, "วิธีทำ / เหตุผล: " + clean_text(q["explain"], 1500), size - 1.5, italic=True, left=0.9)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def file_name(spec: Dict[str, Any], part: str, ext: str) -> str:
    what = {"quiz": "แบบทดสอบ", "midterm": "ข้อสอบกลางภาค", "final": "ข้อสอบปลายภาค"}.get(spec.get("target"), "ข้อสอบ")
    code = re.sub(r'[\\/:*?"<>|\r\n\t ]+', "", str(spec.get("course_code") or ""))[:20]
    return f"{'เฉลย' if part == 'key' else ''}{what}_{code}_{spec.get('term')}-{spec.get('year')}.{ext}".replace("__", "_")
