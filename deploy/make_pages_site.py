"""
Make the folder to upload to Cloudflare Pages: the web app on its own site, talking to the two servers
(failover.py on the servers, frontend/lib/services/backend.dart in the app).

    python deploy/make_pages_site.py https://porpor5.onrender.com https://xxxx.ngrok-free.dev [--out build/pages]

Then in Cloudflare: Workers & Pages -> Create -> Pages -> Upload assets -> pick the folder (or `npx wrangler pages
deploy build/pages`). Why a third site: the page itself is then always online and its ~5 MB download does not count
against Render's 5 GB a month; only the small API answers do.

What changes against frontend/build/web:
  * backends.json  the server list, the first one is tried first
  * index.html     the tab icon pointed at the server ("/api/v1/settings/school-logo"); here it is the built-in icon
                   until the app sets the school logo itself
  * _headers       Cloudflare Pages headers: no caching of the app's entry files, the same security headers as main.py
  * *.gz           left out (Cloudflare compresses by itself)
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "frontend" / "build" / "web"

HEADERS = """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: same-origin
  X-Frame-Options: SAMEORIGIN
/
  Cache-Control: no-cache
/index.html
  Cache-Control: no-cache
/main.dart.js
  Cache-Control: no-cache
/flutter_bootstrap.js
  Cache-Control: no-cache
/backends.json
  Cache-Control: no-store
"""


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("backends", nargs="+", help="server addresses, the usual one first (https://...)")
    ap.add_argument("--out", default=str(ROOT / "build" / "pages"))
    a = ap.parse_args(argv)
    urls = []
    for u in a.backends:
        u = u.strip().rstrip("/")
        if not re.fullmatch(r"https?://[^\s/]+", u):
            print(f"not a server address: {u!r} (example https://porpor5.onrender.com)")
            return 2
        if u.startswith("http://") and not u.startswith(("http://127.0.0.1", "http://localhost")):
            print(f"{u}: use https:// (a page on https cannot call an http server)")
            return 2
        urls.append(u)
    if not (WEB / "index.html").exists():
        print(f"{WEB} has no web build: run  flutter build web --release  in frontend/ first")
        return 2
    out = Path(a.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(WEB, out, ignore=shutil.ignore_patterns("*.gz", "*.gz.tmp"))
    index = out / "index.html"
    html = index.read_text(encoding="utf-8")
    html, n = re.subn(r'href="/api/v1/settings/school-logo[^"]*"', 'href="icons/Icon-192.png"', html)
    index.write_text(html, encoding="utf-8")
    (out / "backends.json").write_text(json.dumps({"backends": urls}, indent=1), encoding="utf-8")
    (out / "_headers").write_text(HEADERS, encoding="utf-8")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"ready: {out}  ({size / 1048576:.1f} MB, {n} icon link(s) changed)")
    print("servers:", ", ".join(urls))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
