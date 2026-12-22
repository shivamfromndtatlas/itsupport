import os
from pathlib import Path
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path):
    """Load KEY=VALUE lines from a local .env file into os.environ.

    Real environment variables win over the file. The file is gitignored;
    see .env.example for the variables it should define.
    """
    if not path.exists():
        return
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _env_bool(name, default):
    return os.environ.get(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


def _env_list(name, default=''):
    return [item.strip() for item in os.environ.get(name, default).split(',') if item.strip()]


_load_env_file(BASE_DIR / '.env')

DEBUG = _env_bool('DJANGO_DEBUG', False)

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured('DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off.')
    # Development-only fallback; never used once DEBUG is off.
    SECRET_KEY = 'django-insecure-dev-only-key-do-not-use-in-production'

ALLOWED_HOSTS = _env_list('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1')

# Key used to encrypt integration credentials stored in the database
# (apps.integrations.fields.EncryptedTextField). Generate one with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Keep it stable: rotating it makes stored credentials unreadable.
FIELD_ENCRYPTION_KEY = os.environ.get('FIELD_ENCRYPTION_KEY', '')


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    'apps.users',
    'apps.organisations',
    'apps.employees',
    'apps.onboarding',
    'apps.sop',
    'apps.inventory',
    'apps.allocation',
    'apps.tickets',
    'apps.integrations',
    'apps.activity_log',
    'apps.assistant',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.activity_log.middleware.ActivityLogMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'backend.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': os.environ.get('DB_NAME', 'it_support_db'),
        'USER': os.environ.get('DB_USER', 'it_support_user'),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '3306'),
        'OPTIONS': {
            'charset': 'utf8mb4',
        },
        'TEST': {
            'NAME': os.environ.get('DB_TEST_NAME', 'test_it_support_db'),
        },
    }
}

AUTH_USER_MODEL = 'users.User'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_PAGINATION_CLASS': None,
    'EXCEPTION_HANDLER': 'backend.exceptions.api_exception_handler',
    'PAGE_SIZE': None,
}

SIMPLE_JWT = {
    'SIGNING_KEY': os.environ.get('JWT_SIGNING_KEY') or SECRET_KEY,
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=8),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'AUTH_HEADER_TYPES': ('Bearer',),
}

CORS_ALLOWED_ORIGINS = _env_list(
    'CORS_ALLOWED_ORIGINS',
    'http://localhost:3000,http://localhost:3001,http://localhost:5173,'
    'http://127.0.0.1:3000,http://127.0.0.1:3001,http://127.0.0.1:5173',
)
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS

if DEBUG:
    CORS_ALLOWED_ORIGIN_REGEXES = [
        r'^http://localhost:\d+$',
        r'^http://127\.0\.0\.1:\d+$',
    ]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = _env_bool('DJANGO_SECURE_COOKIES', True)
    CSRF_COOKIE_SECURE = _env_bool('DJANGO_SECURE_COOKIES', True)
    SECURE_CONTENT_TYPE_NOSNIFF = True

# SureMDM device-location addresses: when SureMDM's own payload has no resolved
# address, reverse-geocode the coordinates via OpenStreetMap Nominatim (results
# are cached). Set SUREMDM_REVERSE_GEOCODE = False to disable the outbound call;
# SUREMDM_GEOCODE_BUDGET caps live lookups per request (cache hits are free).
SUREMDM_REVERSE_GEOCODE = os.environ.get('SUREMDM_REVERSE_GEOCODE', 'true').lower() != 'false'
SUREMDM_GEOCODE_BUDGET = int(os.environ.get('SUREMDM_GEOCODE_BUDGET', '12'))

# Asset dashboard: scrape Dell / Lenovo public support pages for a laptop's or
# monitor's warranty entitlements and original shipped configuration, keyed by
# service tag / serial number. Results are cached on AssetSupportInfo and only
# refreshed on demand. Set VENDOR_SUPPORT_SCRAPE = False to disable the outbound
# request; VENDOR_SUPPORT_TIMEOUT is the per-request timeout in seconds.
VENDOR_SUPPORT_SCRAPE = os.environ.get('VENDOR_SUPPORT_SCRAPE', 'true').lower() != 'false'
VENDOR_SUPPORT_TIMEOUT = int(os.environ.get('VENDOR_SUPPORT_TIMEOUT', '15'))

# Keyboard/mouse idle tracking: laptops running scripts/suremdm/Install-IdleReporter.ps1
# post their idle time to /api/integrations/device-activity/ with this shared
# token in the X-Device-Token header. Empty = the endpoint refuses all reports.
DEVICE_ACTIVITY_TOKEN = os.environ.get('DEVICE_ACTIVITY_TOKEN', '').strip()
# Idle reports older than this are deleted by the inactivity check.
DEVICE_IDLE_RETENTION_DAYS = int(os.environ.get('DEVICE_IDLE_RETENTION_DAYS', '45'))

# Ticket import from IntelleTime notification emails (apps/tickets/email_import.py).
# Reads one mailbox over IMAP, read-only. For Google, the password is an app
# password (myaccount.google.com/apppasswords), never the account's own password.
TICKET_MAIL_HOST = os.environ.get('TICKET_MAIL_HOST', 'imap.gmail.com')
TICKET_MAIL_USER = os.environ.get('TICKET_MAIL_USER', '').strip()
TICKET_MAIL_APP_PASSWORD = os.environ.get('TICKET_MAIL_APP_PASSWORD', '').replace(' ', '')
