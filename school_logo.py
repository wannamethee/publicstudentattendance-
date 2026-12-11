"""
One school logo for every printed document (owner 2026-12-11: "ตั้งใจจะให้โลโก้เชื่อมกันทั้งหมด").

The logo is uploaded once, on the settings page (app_settings.school_logo_path; main.py saves it as uploads/school_logo.png,
or .svg for a vector logo). Everything that prints an emblem asks here instead of looking for a file on its own:
the exam paper (exam_paper.py), the class home-visit reports (home_visit_exporter via main.py) and the attendance summary
(attendance_summary_exporter.py). Replace the logo on the settings page and the next document uses the new one.

A ปพ.5 workbook has its own chain in excel_mapper.get_effective_pp5_logo_path (a ปพ.5-only logo, if the school set one,
then this same school logo); this module is also its last stand-in when the school logo is an .svg that Word cannot place.
"""
from pathlib import Path
from typing import Any, Optional

import database

DB = "school_archive.db"
LOGO_TYPES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")        # pictures Word / Pillow can place (not .svg)


def _usable(p: Any) -> bool:
    return bool(p) and Path(str(p)).exists() and Path(str(p)).suffix.lower() in LOGO_TYPES


def path(db_path: str = DB) -> Optional[str]:
    """The school logo of the settings page as a picture file Word can place, or None (= print no emblem).
    When that logo is missing or an .svg, the ปพ.5 logo chain (which ends at uploads/school_logo.png) stands in."""
    try:
        p = database.get_app_setting("school_logo_path", "", db_path=db_path)
        if _usable(p):
            return str(p)
    except Exception:
        pass
    try:
        from excel_mapper import get_effective_pp5_logo_path
        p = get_effective_pp5_logo_path(db_path)
        return str(p) if _usable(p) else None
    except Exception:
        return None
