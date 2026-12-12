"""
คลังตัวชี้วัดของตัวช่วย AI ออกข้อสอบ: ตัวชี้วัดของหลักสูตรแกนกลางการศึกษาขั้นพื้นฐาน (สพฐ.) ป.1 - ม.6 ทั้ง 8 กลุ่มสาระ
(owner, 2026-12-12: "เพิ่ม เลือกตัวชี้วัดเพื่อสร้างข้อสอบ สำหรับประถมด้วย"). The teacher ticks ตัวชี้วัด (e.g. ค 1.1 ป.4/1)
beside, or instead of, the เรื่อง of lesson_topics.py; every ticked one goes to the AI as a "topic" of the draft with its
code and full text, so each question is written to measure that indicator.

  * indicators_obec.json is OUR OWN reading of the public สพฐ. indicator PDFs ("ตัวชี้วัดระหว่างทางและปลายทาง", curriculum
    2551 revised 2560, interim edition), made earlier for the lesson-media app. It is NOT Academic Hub / AMBER data, so
    unlike lesson_topics.json it is tracked in git and goes into the blank edition. The reading of a PDF is not perfect
    (a few missing spaces), so the teacher checks every question anyway.
    Each row also has kind (ระหว่างทาง / ปลายทาง); that reading is not reliable, so the page does not show it.
        python indicator_library.py import "<path>/indicators_obec2560.json"
  * Grades are the library's own keys: ป.1 ... ป.6, ม.1 ... ม.3, and for ม.4 - ม.6 either ม.4 / ม.5 / ม.6 (คณิตศาสตร์,
    วิทยาศาสตร์) or one shared "ม.4-6" (the other groups publish one list for the whole upper secondary).
  * Without the file the AI page still works: the indicator picker is simply not shown.
"""
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

import lesson_topics          # only its static tables (NAME_RULES, CODE_LETTER); its data file is not needed here

DATA_FILE = Path(__file__).resolve().parent / "indicators_obec.json"
MAX_PICKED = 30             # indicators ticked in one request

# lesson_topics subject id -> the letter that starts this library's codes (ท ค ว ส พ ศ ง ต)
ID_LETTER = {"thai": "ท", "math": "ค", "sci": "ว", "phy": "ว", "chem": "ว", "bio": "ว", "earth": "ว", "tech": "ว",
             "soc": "ส", "hist": "ส", "health": "พ", "art": "ศ", "music": "ศ", "dance": "ศ", "work": "ง",
             "eng": "ต", "cn": "ต"}
LETTER_ORDER = "ทควสพศงต"      # the order of the 8 learning areas in the curriculum documents
GRADE_FULL = {"ป": "ประถมศึกษาปีที่", "ม": "มัธยมศึกษาปีที่"}

_lock = threading.Lock()
_cache: Dict[str, Any] = {}


def grade_key(level: Any) -> str:
    """'ป.4' / 'ป4' / 'ประถมศึกษาปีที่ 4' style level of a course -> 'ป.4' ('' when it is not a school year)."""
    m = re.match(r"^\s*(ป|ม)\.?\s*([0-9])\b", str(level or ""))
    return f"{m.group(1)}.{m.group(2)}" if m else ""


def _grade_sort(g: str):
    m = re.match(r"^(ป|ม)\.(\d)(-\d)?$", g)
    return (0 if m.group(1) == "ป" else 1, int(m.group(2)), 1 if m.group(3) else 0) if m else (9, 9, 0)


def grade_full(grade: str) -> str:
    """'ป.4' -> 'ประถมศึกษาปีที่ 4', 'ม.4-6' -> 'มัธยมศึกษาปีที่ 4-6'."""
    m = re.match(r"^(ป|ม)\.(\d(?:-\d)?)$", grade or "")
    return f"{GRADE_FULL[m.group(1)]} {m.group(2)}" if m else (grade or "")


def _build(data: Any) -> Dict[str, Any]:
    """{letter: {name, grades: {grade: [row, ...]}}} in the order of the file; {} when the file is not a library."""
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return {}
    out: Dict[str, Any] = {}
    for r in rows:
        if not isinstance(r, dict) or not all(str(r.get(k) or "").strip() for k in ("letter", "grade", "code", "text")):
            continue
        s = out.setdefault(str(r["letter"]), {"name": str(r.get("subject") or r["letter"]), "grades": {}})
        s["grades"].setdefault(str(r["grade"]), []).append({
            "code": str(r["code"]).strip(), "std": str(r.get("std") or "").strip(),
            "kind": str(r.get("kind") or "").strip(), "text": " ".join(str(r["text"]).split())})
    for s in out.values():        # the PDF reading is not in curriculum order (1.1 ป.4/1, /2, /11, /7 ...): standard, then number
        for rows in s["grades"].values():
            rows.sort(key=_order)
    return out


def _order(r: Dict[str, str]):
    std = tuple(int(x) for x in re.findall(r"\d+", r["std"].split(" ", 1)[-1])) or (99,)
    m = re.search(r"/(\d+)$", r["code"])
    return std, int(m.group(1)) if m else 999


def _load() -> Dict[str, Any]:
    try:
        st = DATA_FILE.stat()
    except OSError:
        return {"index": {}, "ver": "", "count": 0}
    key = (str(DATA_FILE), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache.get("key") != key:
            try:
                data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            index = _build(data)
            ver = str(data.get("ver") or "") if isinstance(data, dict) else ""
            _cache.update(key=key, value={"index": index, "ver": ver,
                                          "count": sum(len(v) for s in index.values() for v in s["grades"].values())})
        return _cache["value"]


def _index() -> Dict[str, Any]:
    return _load()["index"]


def catalog() -> Dict[str, Any]:
    """What the picker needs: each learning area with its grades (no indicators), how many there are, the edition."""
    idx = _index()
    letters = sorted(idx, key=lambda L: LETTER_ORDER.index(L) if L in LETTER_ORDER else 99)
    return {"subjects": [{"letter": L, "name": idx[L]["name"], "grades": sorted(idx[L]["grades"], key=_grade_sort)} for L in letters],
            "count": _load()["count"], "version": _load()["ver"]}


def indicators(letter: str, grade: str) -> List[Dict[str, str]]:
    """[{code, std, kind, text}] of one learning area and grade, in the order of the curriculum."""
    return [dict(r) for r in (_index().get(letter or "") or {}).get("grades", {}).get(grade or "", [])]


def _pick_grade(grades: Dict[str, Any], want: str) -> str:
    if want in grades:
        return want
    if re.match(r"^ม\.[4-6]$", want) and "ม.4-6" in grades:
        return "ม.4-6"
    return ""


def guess(code: str, name: str, level: str) -> Dict[str, str]:
    """The learning area and grade of a course: by its name first (คณิตศาสตร์, ภาษาอังกฤษ, ...), then by the first letter of
    its code; an area that has the course's grade wins over one that has not. subject '' = no idea, the teacher picks."""
    idx = _index()
    ids = [sid for sid, pat in lesson_topics.NAME_RULES if re.search(pat, name or "", re.I)]
    by_code = lesson_topics.CODE_LETTER.get((code or "").strip()[:1])
    if by_code:
        ids.append(by_code)
    letters = [ID_LETTER[i] for i in ids if i in ID_LETTER and ID_LETTER[i] in idx]
    want = grade_key(level)
    for L in letters:
        g = _pick_grade(idx[L]["grades"], want)
        if g:
            return {"subject": L, "grade": g}
    return {"subject": letters[0] if letters else "", "grade": ""}


def resolve(letter: str, grade: str, codes: Any) -> Dict[str, Any]:
    """
    The teacher's ticks checked against the library. topics = [{label, text, kind: 'indicator'}] in curriculum order
    (a code the library does not have for this area and grade is dropped); the AI gets text, the review card shows label.
    """
    s = _index().get(letter or "") or {}
    rows = (s.get("grades") or {}).get(grade or "") or []
    want = {str(c).strip() for c in (codes if isinstance(codes, list) else [])[:MAX_PICKED * 3]}
    topics = [{"label": r["code"], "text": f"ตัวชี้วัด {r['code']}: {r['text']}", "kind": "indicator"}
              for r in rows if r["code"] in want][:MAX_PICKED]
    return {"topics": topics, "subject_name": s.get("name") or "", "grade_full": grade_full(grade) if topics else ""}


# ---------------------------------------------------------------- import
def import_json(path: str) -> Dict[str, int]:
    """Read the indicator file made for lesson-media (rows of letter / subject / grade / std / code / kind / text) and keep
    only what this page needs in indicators_obec.json."""
    src = Path(path)
    if not src.is_file():
        raise RuntimeError(f"ไม่พบไฟล์ {src}")
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except ValueError:
        raise RuntimeError("อ่านไฟล์ไม่สำเร็จ: ไม่ใช่ไฟล์ JSON") from None
    index = _build(data)
    n = sum(len(v) for s in index.values() for v in s["grades"].values())
    if not n:
        raise RuntimeError("ไฟล์นี้ไม่มีตัวชี้วัด")
    rows = [{"letter": L, "subject": s["name"], "grade": g, "std": r["std"], "code": r["code"], "kind": r["kind"], "text": r["text"]}
            for L, s in index.items() for g, rs in s["grades"].items() for r in rs]
    out = {"ver": str(data.get("ver") or ""), "source": "สพฐ. ตัวชี้วัดระหว่างทางและตัวชี้วัดปลายทาง (อ่านจากไฟล์ PDF ของ สพฐ.)", "rows": rows}
    tmp = DATA_FILE.with_name(DATA_FILE.name + ".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, DATA_FILE)
    return {"subjects": len(index), "indicators": n}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 3 and sys.argv[1] == "import":
        r = import_json(sys.argv[2])
        print(f"นำเข้าแล้ว {r['subjects']} กลุ่มสาระ {r['indicators']:,} ตัวชี้วัด -> {DATA_FILE.name}")
    else:
        print(__doc__)
