"""
cloud_mode.py - one switch for running on a cloud host (Render / any container) instead of the school PC.

SGS_CLOUD=1 means: the disk is wiped on every restart or deploy, the CPU is small and shared, and every request
arrives through the host's proxy. What changes when it is on:
  * auth.client_ip      the login throttle counts by the address the proxy puts in X-Forwarded-For
                        (SGS_TRUST_PROXY_HOPS entries from the right, default 1 = the one the proxy itself added)
  * ปพ.5 files          built when someone opens one, not all at start-up (excel_mapper.MISSING_XLSX_BUILDER),
                        PDFs are not pre-exported in the background
  * nightly archive     the .zip backup on the host disk is skipped (it would be wiped); the school PC keeps the
                        copy with deploy/supabase_backup.py
  * Gemini key          GEMINI_API_KEY from the host's settings (a key saved from the web page is lost on restart)
Without SGS_CLOUD nothing here is used and the school PC behaves as before.
"""
import os


def is_cloud() -> bool:
    return os.environ.get("SGS_CLOUD", "").strip() == "1"


def proxy_hops() -> int:
    try:
        return max(1, int(os.environ.get("SGS_TRUST_PROXY_HOPS", "1")))
    except ValueError:
        return 1
