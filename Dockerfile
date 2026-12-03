FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    APP_ENV=production \
    IT_HOST=0.0.0.0 \
    IT_PORT=8080 \
    IT_THREADS=8 \
    IT_DB_PATH=/app/data/inventory.db \
    IT_BACKUP_DIR=/app/data/backups \
    IT_UPLOAD_DIR=/app/data/uploads \
    IT_VAULT_DIR=/app/data/vault \
    IT_AUTH_MODE=hybrid

WORKDIR /app

# Headless LibreOffice + core fonts required for DOCX-to-PDF allotment forms
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-writer \
      fonts-liberation \
      fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py config.py wsgi.py README.md ./
COPY itam ./itam
COPY templates ./templates
COPY static ./static

RUN groupadd --system itam && useradd --system --gid itam --home /app itam \
    && mkdir -p /app/data/backups /app/data/uploads /app/data/vault/documents /app/data/vault/signatures /app/data/vault/photos /app/data/vault/audit_exports \
    && chown -R itam:itam /app

USER itam

EXPOSE 8080
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)" || exit 1

CMD ["python", "wsgi.py"]
