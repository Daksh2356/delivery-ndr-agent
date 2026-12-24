import json, os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
TMS_API_KEY = os.getenv("TMS_API_KEY", "")
PUBLIC_URL = os.getenv("PUBLIC_URL", os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
EVAL_HOOKS = os.getenv("EVAL_HOOKS", "").lower() in ("1", "true", "yes")
OPS_PASSWORD = os.getenv("OPS_PASSWORD", "")
AUTO_POLL = os.getenv("AUTO_POLL", "").lower() in ("1", "true", "yes")
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "300"))
MAX_NEW_PER_POLL = int(os.getenv("MAX_NEW_PER_POLL", "25"))
REMIND_AFTER_MIN = float(os.getenv("REMIND_AFTER_MIN", "30"))
STATE_FILE = os.getenv("STATE_FILE", str(ROOT / "state.json"))
BRANDS = json.loads((ROOT / "brands.json").read_text(encoding="utf-8"))

def brand(name):
    return {**BRANDS["default"], **BRANDS.get(name, {})}
