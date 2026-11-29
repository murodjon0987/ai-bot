import os
from dotenv import load_dotenv

load_dotenv()


def _bool_env(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _int_env(name: str, default: int) -> int:
    val = os.getenv(name)
    if val is None:
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


USE_TEST_BOT = _bool_env("USE_TEST_BOT", False)

BOT_TOKEN = (
    os.getenv("TEST_BOT_TOKEN") if USE_TEST_BOT and os.getenv("TEST_BOT_TOKEN")
    else os.getenv("BOT_TOKEN", "")
)
BOT_USERNAME = (
    os.getenv("TEST_BOT_USERNAME") if USE_TEST_BOT and os.getenv("TEST_BOT_USERNAME")
    else os.getenv("BOT_USERNAME", "fotostudyo_bot")
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = (
    os.path.join(BASE_DIR, os.getenv("TEST_DB_PATH", "test_database.db"))
    if USE_TEST_BOT
    else os.path.join(BASE_DIR, os.getenv("DB_PATH", "database.db"))
)

# Feature flags
FEATURE_PAYMENTS = _bool_env("FEATURE_PAYMENTS", False)
FEATURE_LEGACY_AI = _bool_env("FEATURE_LEGACY_AI", False)
FEATURE_NO_WATERMARK_REF = _bool_env("FEATURE_NO_WATERMARK_REF", False)

# Limits & security
DAILY_LIMIT_INVITE = _int_env("DAILY_LIMIT_INVITE", 3)
DAILY_LIMIT_3X4 = _int_env("DAILY_LIMIT_3X4", 3)
RATE_LIMIT_PER_MIN = _int_env("RATE_LIMIT_PER_MIN", 5)
MAX_IMAGE_MB = _int_env("MAX_IMAGE_MB", 20)
GLOBAL_DAILY_COST_CAP = _int_env("GLOBAL_DAILY_COST_CAP", 1000)
FILE_TTL_SECONDS = _int_env("FILE_TTL_SECONDS", 3600)
REFERRAL_DAILY_BONUS_CAP = _int_env("REFERRAL_DAILY_BONUS_CAP", 3)
INVITE_MAX_EDITS = _int_env("INVITE_MAX_EDITS", 5)

# 3x4 Hujjat foto konfiguratsiyasi
try:
    HEAD_RATIO = float(os.getenv("HEAD_RATIO", "0.72"))
except ValueError:
    HEAD_RATIO = 0.72
MIN_EYE_CHIN_PX = _int_env("MIN_EYE_CHIN_PX", 160)

# Admin IDs
_raw_admins = os.getenv("ADMIN_IDS", "")
ADMIN_IDS: set[int] = set()
for part in _raw_admins.split(","):
    part = part.strip()
    if part.isdigit():
        ADMIN_IDS.add(int(part))

_legacy_admin_id = _int_env("ADMIN_ID", 0)
if _legacy_admin_id:
    ADMIN_IDS.add(_legacy_admin_id)
