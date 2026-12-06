"""
cloud_config.py - settings of the cloud features from a file next to the program (cloud.env), read before anything else.

The school PC is started by run_background.bat and nobody wants to put a database password into a launcher: put the
lines in `cloud.env` (git-ignored, one KEY=value per line, # starts a comment):

    SGS_ROLE=school
    SGS_PRIMARY=school
    SGS_CLOUD_URL=postgresql://...           the Supabase Session pooler address (port 5432)
    SGS_SELF_URL=https://<the school's ngrok domain>
    SGS_PEER_URL=https://<the cloud server>.onrender.com

A value that is already set in the real environment wins. Without the file nothing changes.
"""
import os
from pathlib import Path

FILE = Path(__file__).resolve().parent / "cloud.env"


def load() -> list:
    """Put the file's settings into os.environ (those not set yet). Returns the names it set."""
    done = []
    try:
        text = FILE.read_text(encoding="utf-8-sig")
    except OSError:
        return done
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value
            done.append(key)
    return done
