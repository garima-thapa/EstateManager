"""Application configuration. Everything sensitive comes from environment variables."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    # NOTE: set SECRET_KEY in production. The fallback only exists for local development.
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-secret-change-me")
    DATABASE = os.environ.get("DATABASE_PATH", str(BASE_DIR / "real_estate.db"))

    UPLOAD_FOLDER = str(BASE_DIR / "static" / "images" / "properties")
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB per request

    # Initial admin bootstrap (read in database.py). If INITIAL_ADMIN_PASS is not set a
    # strong random password is generated and printed once, so no password lives in source.
    INITIAL_ADMIN_USER = os.environ.get("INITIAL_ADMIN_USER", "admin")
    INITIAL_ADMIN_EMAIL = os.environ.get("INITIAL_ADMIN_EMAIL", "admin@example.com")
    INITIAL_ADMIN_PASS = os.environ.get("INITIAL_ADMIN_PASS")  # may be None
    DEMO_USER_PASS = os.environ.get("DEMO_USER_PASS")  # shared password for seeded demo users

    SEED_DEMO_DATA = env_bool("SEED_DEMO_DATA", True)

    CURRENCY = os.environ.get("CURRENCY_SYMBOL", "Rs ")
    PER_PAGE = 10
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", False)
