# ระบบ ปพ.5 on a cloud container (Render or any Docker host). Data lives in Postgres (Supabase): nothing in this
# image is school data, and the container's disk is thrown away on every restart (see cloud_mode.py, filestore.py).
#
#   docker build -t porpor5 .
#   docker run -p 8000:8000 -e SGS_DATABASE_URL=... -e SCHOOL_AUTH_SECRET=... porpor5
#
# Settings (environment, set in the host's dashboard, never in this file):
#   SGS_DATABASE_URL     postgresql://... Supabase Session pooler (port 5432)          required
#   SCHOOL_AUTH_SECRET   login signing secret; same value as the school PC keeps teachers logged in   required
#   GEMINI_API_KEY       ตัวช่วย AI (optional)
#   SGS_TRUST_PROXY_HOPS how many proxies append to X-Forwarded-For (default 1)
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Bangkok \
    LANG=C.UTF-8 \
    OPENBLAS_NUM_THREADS=1 \
    SGS_CLOUD=1 \
    PORT=8000

# LibreOffice without a desktop (ปพ.5 Excel -> PDF), Thai fonts, Tesseract Thai (exam scans), time zone data
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libreoffice-calc-nogui libreoffice-writer-nogui \
      fontconfig fonts-thai-tlwg tesseract-ocr tesseract-ocr-tha tzdata ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# TH SarabunPSK + "Cordia New" mapped to it, the same as deploy/linux/setup.sh
COPY deploy/linux/fonts/ /usr/local/share/fonts/schooltranscription/
COPY deploy/linux/60-school-thai-fonts.conf /etc/fonts/conf.d/60-school-thai-fonts.conf
RUN fc-cache -f >/dev/null && fc-match "TH SarabunPSK" && fc-match "Cordia New"

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# .dockerignore lets in only program files (no database, photos, ปพ.5 outputs, secrets)
COPY . .

RUN useradd --create-home --uid 10001 app \
 && mkdir -p uploads outputs output data backups \
 && chown -R app:app /app
USER app

EXPOSE 8000
# ONE worker: the ปพ.5 refresh queue, file locks and the filestore copy live in one process
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT} --workers 1 --timeout-keep-alive 30 --log-level info --no-access-log"]
