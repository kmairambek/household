import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

from .environment import env_bool, env_choice, env_int, env_list

BASE_DIR = Path(__file__).resolve().parent.parent
DEBUG = env_bool("DJANGO_DEBUG")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY or len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY to a random value of at least 50 characters.")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django_bolt",
    "household",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "household.telegram_auth.ChannelSessionMiddleware",
    "household.telegram_auth.TelegramCSRFMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
DATABASES = {
    "default": dj_database_url.parse(
        os.environ.get("DATABASE_URL", f"sqlite:///{BASE_DIR / 'db.sqlite3'}"), conn_max_age=0
    )
}
if DATABASES["default"]["ENGINE"].endswith("sqlite3"):
    if not DEBUG and os.environ.get("HOUSEHOLD_TESTING") != "1":
        raise ImproperlyConfigured(
            "Production requires PostgreSQL. SQLite is for local development and tests."
        )
    DATABASES["default"]["OPTIONS"] = {"timeout": 20, "transaction_mode": "IMMEDIATE"}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_AGE = 60 * 60 * 12
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
SECURE_SSL_REDIRECT = not DEBUG
# Trust this only behind the bundled proxy; the API has no published container port.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
# The proxy allows 8 MB for a voice recording, 5 MB for one part of a file and 256 KB for anything else.
DATA_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024
BOLT_MAX_UPLOAD_SIZE = 8 * 1024 * 1024
BOLT_DEFAULT_API = "household.api:api"
HOUSEHOLD_REGISTRATION = env_bool("HOUSEHOLD_REGISTRATION")
# An operator-configured endpoint; never supplied by a model or HTTP caller.
AI_PROVIDER = os.environ.get("AI_PROVIDER", "disabled")
AI_BASE_URL = os.environ.get("AI_BASE_URL", "http://localhost:11434/v1")
AI_MODEL = os.environ.get("AI_MODEL", "")
# A smaller local model that only settles what a message asks for. Empty: the chosen model does that too.
AI_SMALL_MODEL = os.environ.get("AI_SMALL_MODEL", "").strip()
AI_API_KEY = os.environ.get("AI_API_KEY", "")
AI_ALLOW_CLOUD = env_bool("AI_ALLOW_CLOUD")
AI_LOCAL_BASE_URL = os.environ.get("AI_LOCAL_BASE_URL", "http://host.docker.internal:11434/v1")
# Explicit opt-in for an operator-controlled Ollama gateway over public HTTPS.
AI_LOCAL_REMOTE_ORIGIN = os.environ.get("AI_LOCAL_REMOTE_ORIGIN", "").rstrip("/")
AI_LOCAL_API_KEY = os.environ.get("AI_LOCAL_API_KEY", "")
AI_CLOUD_BASE_URL = os.environ.get("AI_CLOUD_BASE_URL", "")
# Browser-based tools that may call /mcp. Claude and ChatGPT call it from their own servers.
MCP_ALLOWED_ORIGINS = env_list("MCP_ALLOWED_ORIGINS", "https://claude.ai,https://chatgpt.com")
# A person's own ChatGPT plan. Fixed addresses; only tests replace them.
CHATGPT_AUTH_URL = "https://auth.openai.com"
CHATGPT_API_URL = "https://api.openai.com/v1"
AI_LOCAL_MODELS = [
    v.strip() for v in os.environ.get("AI_LOCAL_MODELS", "qwen3:4b,qwen3:8b").split(",") if v.strip()
]
AI_CLOUD_MODELS = [v.strip() for v in os.environ.get("AI_CLOUD_MODELS", "").split(",") if v.strip()]
HOUSEHOLD_ALLOW_SIMULATOR = env_bool("HOUSEHOLD_ALLOW_SIMULATOR")
SPEECH_BASE_URL = os.environ.get("SPEECH_BASE_URL", "")
SPEECH_MODEL = os.environ.get("SPEECH_MODEL", "base")
# Exact destinations approved by the installation operator. HTTP is restricted to
# the bundled local receiver; HTTPS destinations may not contain credentials.
WEBHOOK_ALLOWED_URLS = [v.strip() for v in os.environ.get("WEBHOOK_ALLOWED_URLS", "").split(",") if v.strip()]

SPEECH_LANGUAGE_HINT = env_choice("SPEECH_LANGUAGE_HINT", ("auto", "locale", "off"), "auto")
HOUSEHOLD_LOCALES = env_list("HOUSEHOLD_LOCALES", "en,ru")
HOUSEHOLD_DEFAULT_LOCALE = os.environ.get("HOUSEHOLD_DEFAULT_LOCALE", "en").strip()
HOUSEHOLD_DEFAULT_TIMEZONE = os.environ.get("HOUSEHOLD_DEFAULT_TIMEZONE", "UTC").strip()
HOUSEHOLD_DEFAULT_CURRENCY = os.environ.get("HOUSEHOLD_DEFAULT_CURRENCY", "USD").strip().upper()
TRUSTED_PROXY_CIDRS = env_list("TRUSTED_PROXY_CIDRS", "127.0.0.0/8,::1/128")
# Request limits count each person's address. Without this, a whole family shares the proxy's.
BOLT_TRUSTED_PROXIES = TRUSTED_PROXY_CIDRS
WEBAUTHN_ENABLED = env_bool("WEBAUTHN_ENABLED", True)
WEBAUTHN_RP_ID = os.environ.get("WEBAUTHN_RP_ID", "localhost").strip().lower()
WEBAUTHN_RP_NAME = os.environ.get("WEBAUTHN_RP_NAME", "Household").strip()
WEBAUTHN_ORIGINS = env_list("WEBAUTHN_ORIGINS", "http://localhost:8088")
ATTACHMENTS_ENABLED = env_bool("ATTACHMENTS_ENABLED")
ATTACHMENT_ROOT = os.environ.get("ATTACHMENT_ROOT", "/var/lib/household/objects")
# Every file is scanned before anybody can open it. "off" is the operator's own decision, for a small
# server without the scanner. The app then says next to each new file that it was not checked.
FILE_SCANNER = env_choice("FILE_SCANNER", ("clamav", "off"), "clamav")
FILE_MAX_MB = env_int("FILE_MAX_MB", 500, 1, 10_000)
FILE_QUOTA_GB = env_int("FILE_QUOTA_GB", 20, 1, 100_000)
CLAMAV_HOST = os.environ.get("CLAMAV_HOST", "clamav").strip()
CLAMAV_PORT = int(os.environ.get("CLAMAV_PORT", "3310"))

# Reject broken installation defaults before accepting household data.
import ipaddress  # noqa: E402
import re  # noqa: E402
from urllib.parse import urlparse  # noqa: E402
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError  # noqa: E402

import pycountry  # noqa: E402

if not HOUSEHOLD_LOCALES or HOUSEHOLD_DEFAULT_LOCALE not in HOUSEHOLD_LOCALES:
    raise ImproperlyConfigured("HOUSEHOLD_DEFAULT_LOCALE must be listed in HOUSEHOLD_LOCALES")
if any(
    not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", value) or len(value) > 12
    for value in HOUSEHOLD_LOCALES
):
    raise ImproperlyConfigured("HOUSEHOLD_LOCALES must contain language tags of at most 12 characters")
try:
    ZoneInfo(HOUSEHOLD_DEFAULT_TIMEZONE)
    for proxy in TRUSTED_PROXY_CIDRS:
        ipaddress.ip_network(proxy, strict=False)
except (ValueError, ZoneInfoNotFoundError) as exc:
    raise ImproperlyConfigured("Invalid default timezone or trusted proxy CIDR") from exc
if pycountry.currencies.get(alpha_3=HOUSEHOLD_DEFAULT_CURRENCY) is None:
    raise ImproperlyConfigured("HOUSEHOLD_DEFAULT_CURRENCY must be an ISO 4217 code")
if not 1 <= CLAMAV_PORT <= 65535:
    raise ImproperlyConfigured("CLAMAV_PORT must be a TCP port")
if WEBAUTHN_ENABLED:
    if not WEBAUTHN_RP_ID or not WEBAUTHN_ORIGINS:
        raise ImproperlyConfigured("Passkeys require WEBAUTHN_RP_ID and WEBAUTHN_ORIGINS")
    for origin in WEBAUTHN_ORIGINS:
        try:
            parsed = urlparse(origin)
            _ = parsed.port
            valid = bool(parsed.hostname) and (
                parsed.hostname == WEBAUTHN_RP_ID or parsed.hostname.endswith("." + WEBAUTHN_RP_ID)
            )
            valid = valid and not (
                parsed.path
                or parsed.params
                or parsed.query
                or parsed.fragment
                or parsed.username
                or parsed.password
            )
            valid = valid and (
                parsed.scheme == "https"
                or (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"})
            )
        except ValueError:
            valid = False
        if not valid:
            raise ImproperlyConfigured(
                "Each WEBAUTHN_ORIGINS entry must be an exact HTTPS origin matching the RP ID (HTTP loopback is allowed)"
            )


HOUSEHOLD_VERSION = os.environ.get("HOUSEHOLD_VERSION", "local")
HOUSEHOLD_AUTO_MIGRATE = env_bool("HOUSEHOLD_AUTO_MIGRATE", True)
SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
SENTRY_ENVIRONMENT = os.environ.get("SENTRY_ENVIRONMENT", "production")
WORKER_HEARTBEAT_PATH = os.environ.get("WORKER_HEARTBEAT_PATH", "/tmp/worker-heartbeat")
METRICS_ALLOWED_CIDRS = env_list(
    "METRICS_ALLOWED_CIDRS", ",".join([*TRUSTED_PROXY_CIDRS, "127.0.0.0/8", "::1/128"])
)
TELEGRAM_MODE = env_choice("TELEGRAM_MODE", ("off", "webhook", "polling"), "off")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "").strip()
TELEGRAM_APP_NAME = os.environ.get("TELEGRAM_APP_NAME", "").strip()
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
TELEGRAM_INITDATA_MAX_AGE = int(os.environ.get("TELEGRAM_INITDATA_MAX_AGE", "600"))
TELEGRAM_FRAME_ANCESTORS = os.environ.get(
    "TELEGRAM_FRAME_ANCESTORS", "https://web.telegram.org https://webk.telegram.org https://webz.telegram.org"
).split()
SITE_ADDRESS = os.environ.get("SITE_ADDRESS", "localhost").strip()
_site = urlparse(SITE_ADDRESS if "://" in SITE_ADDRESS else "https://" + SITE_ADDRESS)
SITE_URL = (SITE_ADDRESS if "://" in SITE_ADDRESS else "https://" + SITE_ADDRESS).rstrip("/")
if SITE_ADDRESS.startswith(":"):
    SITE_URL = "http://localhost:8088"
try:
    for cidr in METRICS_ALLOWED_CIDRS:
        ipaddress.ip_network(cidr, strict=False)
except ValueError as exc:
    raise ImproperlyConfigured("Invalid METRICS_ALLOWED_CIDRS") from exc
if not 30 <= TELEGRAM_INITDATA_MAX_AGE <= 3600:
    raise ImproperlyConfigured("TELEGRAM_INITDATA_MAX_AGE must be between 30 and 3600 seconds")
if not TELEGRAM_FRAME_ANCESTORS or any(
    value not in {"https://web.telegram.org", "https://webk.telegram.org", "https://webz.telegram.org"}
    for value in TELEGRAM_FRAME_ANCESTORS
):
    raise ImproperlyConfigured("Telegram frame ancestors must be exact supported Telegram HTTPS origins")
if TELEGRAM_MODE != "off":
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{35,}", TELEGRAM_BOT_TOKEN):
        raise ImproperlyConfigured("Set a valid TELEGRAM_BOT_TOKEN")
    if not re.fullmatch(
        r"[A-Za-z0-9_]{5,32}", TELEGRAM_BOT_USERNAME
    ) or not TELEGRAM_BOT_USERNAME.lower().endswith("bot"):
        raise ImproperlyConfigured("Set TELEGRAM_BOT_USERNAME without @")
    if TELEGRAM_APP_NAME and not re.fullmatch(r"[A-Za-z0-9_]{3,30}", TELEGRAM_APP_NAME):
        raise ImproperlyConfigured("Invalid TELEGRAM_APP_NAME")
    if TELEGRAM_MODE == "webhook":
        if (
            _site.scheme != "https"
            or not _site.hostname
            or _site.hostname in {"localhost", "127.0.0.1", "::1"}
            or _site.path not in {"", "/"}
            or _site.query
            or _site.fragment
            or _site.username
            or _site.password
            or DEBUG
        ):
            raise ImproperlyConfigured(
                "Telegram webhooks require a public HTTPS SITE_ADDRESS and DJANGO_DEBUG=false"
            )
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", TELEGRAM_WEBHOOK_SECRET):
            raise ImproperlyConfigured("Set a random TELEGRAM_WEBHOOK_SECRET of at least 32 characters")

# Allowlisted JSON output; request and exception payloads never enter logs.
from .logging import LOGGING  # noqa: E402,F401
