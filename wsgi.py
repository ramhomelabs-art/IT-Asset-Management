"""Production WSGI entry point using Waitress."""
import os
os.environ.setdefault("APP_ENV", "production")

from waitress import serve
from app import app
from config import get_config

cfg = get_config()

if __name__ == "__main__":
    print(f"[PROD] Serving IT Asset Management via Waitress on http://{cfg.HOST}:{cfg.PORT} (threads={cfg.THREADS})")
    serve(app, host=cfg.HOST, port=cfg.PORT, threads=cfg.THREADS)
