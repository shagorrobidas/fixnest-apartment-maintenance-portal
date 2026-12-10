import os
from pathlib import Path
from .admin_theme import UNFOLD
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
ENV = os.getenv
PROD = ENV("APP_ENV") == "production"
DEBUG = not PROD
SECRET_KEY = ENV("SECRET_KEY", "")
if PROD and (
    len(SECRET_KEY) < 50 or not ENV("ALLOWED_HOSTS") or not ENV("POSTGRES_HOST")
):
    raise ImproperlyConfigured(
        "Set a strong SECRET_KEY, ALLOWED_HOSTS and POSTGRES_HOST for production."
    )
SECRET_KEY = SECRET_KEY or "django-insecure-local-development-only-not-for-production"
ALLOWED_HOSTS = ENV("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],192.168.1.119,*").split(
    ","
)
CSRF_TRUSTED_ORIGINS = [v for v in ENV("CSRF_TRUSTED_ORIGINS", "").split(",") if v]
INSTALLED_APPS = [
    "unfold",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_ckeditor_5",
    "portal",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "portal.middleware.TemporaryPasswordMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "builtins": ["portal.templatetags.website_text"],
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "portal.views.shell",
                "portal.site_text.website_text",
            ],
        },
    }
]
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
}
if ENV("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": ENV("POSTGRES_HOST"),
            "PORT": ENV("POSTGRES_PORT", "5432"),
            "NAME": ENV("POSTGRES_DB", "fixnest"),
            "USER": ENV("POSTGRES_USER", "fixnest"),
            "PASSWORD": ENV("POSTGRES_PASSWORD"),
            "OPTIONS": {"sslmode": ENV("POSTGRES_SSLMODE", "prefer")},
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        }
    }
AUTH_USER_MODEL = "portal.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + v}
    for v in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_AGE = 60 * 60 * 24  # 1 day
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Dhaka"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_ROOT = Path(ENV("PRIVATE_MEDIA_ROOT", str(BASE_DIR / "private_uploads")))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if PROD
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 10
# Local SMTP credentials are kept in the ignored .env file.
local_mail = {}
if not PROD and (BASE_DIR / ".env").is_file():
    for line in (BASE_DIR / ".env").read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and (key.startswith("EMAIL_") or key == "DEFAULT_FROM_EMAIL"):
            local_mail[key] = value.strip()


def mail_setting(name, default):
    return ENV(name, local_mail.get(name, default))


EMAIL_BACKEND = mail_setting(
    "EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend"
    if PROD
    else "django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = mail_setting("EMAIL_HOST", "localhost")
EMAIL_PORT = int(mail_setting("EMAIL_PORT", "587"))
EMAIL_HOST_USER = mail_setting("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = mail_setting("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = mail_setting("EMAIL_USE_TLS", "1") == "1"
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = mail_setting("DEFAULT_FROM_EMAIL", "fixnest@example.test")
PASSWORD_RESET_TIMEOUT = 3600 * 24
if PROD:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = int(ENV("SECURE_HSTS_SECONDS", "3600"))
    if ENV("TRUST_HTTPS_PROXY") == "1":
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

CKEDITOR_5_CONFIGS = {
    "listing": {
        "licenseKey": ENV("CKEDITOR_LICENSE_KEY", "GPL"),
        "toolbar": [
            "heading",
            "|",
            "bold",
            "italic",
            "bulletedList",
            "numberedList",
            "|",
            "undo",
            "redo",
        ],
    }
}
CK_EDITOR_5_UPLOAD_FILE_VIEW_NAME = "rental_inline_upload"
