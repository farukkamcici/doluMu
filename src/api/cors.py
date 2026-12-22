"""Which websites may call the API from a browser."""

import json
from pathlib import Path

# The website's address, shared with the frontend (frontend/src/lib/app.ts). The image ships this folder.
SITE_FILE = Path(__file__).parents[2] / "frontend" / "public" / "data" / "site.json"
SITE_URL = json.loads(SITE_FILE.read_text(encoding="utf-8"))["url"]

# Only addresses we hold: whoever owns a domain listed here can call the API as our website.
DEFAULT_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000", SITE_URL]


def allowed_origins(env: str | None) -> list[str]:
    """CORS_ALLOW_ORIGINS (comma separated) replaces the defaults."""
    return [origin.strip() for origin in env.split(",") if origin.strip()] if env else DEFAULT_ORIGINS
