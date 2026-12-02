"""Environment configuration for Development and Production."""
import os


def _load_dotenv(env_path):
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_load_dotenv(os.path.join(BASE_DIR, ".env"))


class BaseConfig:
    APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
    IS_PROD = APP_ENV == "production"
    SECRET_KEY = os.environ.get("IT_SECRET_KEY", "it-asset-mgmt-local-secret-2026")
    DB_PATH = os.environ.get("IT_DB_PATH", os.path.join(BASE_DIR, "inventory.db"))
    HOST = os.environ.get("IT_HOST", "0.0.0.0" if IS_PROD else "127.0.0.1")
    PORT = int(os.environ.get("IT_PORT", "8080"))
    THREADS = int(os.environ.get("IT_THREADS", "8"))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("IT_COOKIE_SECURE", "0") == "1"
    DEBUG = (not IS_PROD) and os.environ.get("IT_DEBUG", "1") == "1"
    TEMPLATES_AUTO_RELOAD = not IS_PROD
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # 25 MB upload limit


def get_config():
    return BaseConfig
