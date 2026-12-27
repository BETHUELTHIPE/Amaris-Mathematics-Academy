import logging
import os
import re
import secrets
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

from amaris_cms.database_policy import assert_protected_database
from assistant_history.database import RUNTIME_ALIAS, build_connection

from .celery_history_config import configure_celery_history

BASE_DIR = Path(__file__).resolve().parent.parent


# ECS injects runtime settings as environment variables and task secrets.
# These optional files are for local development.
load_dotenv(BASE_DIR / ".env", override=False)
load_dotenv(BASE_DIR.parent / ".env", override=False)


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [value.strip() for value in os.getenv(name, default).split(",") if value.strip()]


# Enable after the six-file frontend is live and backend/staging acceptance passes.
TUTOR_REQUIRE_SIX_DOCUMENTS = env_bool("TUTOR_REQUIRE_SIX_DOCUMENTS", False)
# Explicit, environment-specific recruitment mailbox and protected Django Admin origin.
TUTOR_APPLICATION_ADMIN_EMAILS = env_list("TUTOR_APPLICATION_ADMIN_EMAILS")
TUTOR_APPLICATION_ADMIN_BASE_URL = os.getenv("TUTOR_APPLICATION_ADMIN_BASE_URL", "").rstrip("/")

DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if not SECRET_KEY and not DEBUG:
    raise RuntimeError("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is false.")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_urlsafe(64)

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "student_support",
    "marketing",
    "assistant_history",
    "jazzmin",
    "amaris_cms.admin_config.AmarisAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_prometheus",
    "corsheaders",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "storages",
    "content",
]

MIDDLEWARE = [
    "django_prometheus.middleware.PrometheusBeforeMiddleware",
    "amaris_cms.middleware.CorrelationReferenceMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "amaris_cms.middleware.AdminPopupFrameOptionsMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
    "amaris_cms.middleware.PublicApiConditionalGetMiddleware",
    "content.student_activity.StudentActivityMiddleware",
]

ROOT_URLCONF = "amaris_cms.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
WSGI_APPLICATION = "amaris_cms.wsgi.application"
ASGI_APPLICATION = "amaris_cms.asgi.application"

if not DEBUG and not os.getenv("DATABASE_URL"):
    raise RuntimeError("DATABASE_URL must be set to the private PostgreSQL connection string.")

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=int(os.getenv("DATABASE_CONN_MAX_AGE", "600")),
        conn_health_checks=True,
        ssl_require=env_bool("DATABASE_SSL_REQUIRED", False),
    )
}

# Assistant records never use the default database (including SQLite staging).
DATABASE_ROUTERS = ["assistant_history.database.AssistantDatabaseRouter"]
_assistant_url = os.getenv("AMARIS_ASSISTANT_DATABASE_URL", "").strip()
if _assistant_url:
    try:
        DATABASES[RUNTIME_ALIAS] = build_connection(_assistant_url)
    except ValueError:
        # Keep the existing site available; Assistant returns 503 without an alias.
        logging.getLogger(__name__).warning("Assistant PostgreSQL settings were rejected; chat history disabled.")
del _assistant_url

SUPABASE_DATABASE_REQUIRED = env_bool("SUPABASE_DATABASE_REQUIRED", not DEBUG)
SUPABASE_PROJECT_REF = os.getenv("SUPABASE_PROJECT_REF", "").strip()
# Name the RDS endpoint here when this environment's database is on Amazon RDS instead of Supabase.
AWS_RDS_DATABASE_HOST = os.getenv("AWS_RDS_DATABASE_HOST", "").strip()
if SUPABASE_DATABASE_REQUIRED:
    assert_protected_database(DATABASES["default"], supabase_ref=SUPABASE_PROJECT_REF, rds_host=AWS_RDS_DATABASE_HOST)
if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
    database_schema = os.getenv("DATABASE_SCHEMA", "").strip()
    if database_schema and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", database_schema):
        raise RuntimeError("DATABASE_SCHEMA must be a simple Postgres schema identifier.")
    DATABASES["default"].setdefault("OPTIONS", {}).update(
        {
            "connect_timeout": int(os.getenv("DATABASE_CONNECT_TIMEOUT", "5")),
            "options": " ".join(
                [
                    f"-c statement_timeout={int(os.getenv('DATABASE_STATEMENT_TIMEOUT_MS', '30000'))}",
                    (
                        "-c idle_in_transaction_session_timeout="
                        f"{int(os.getenv('DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS', '30000'))}"
                    ),
                    *([f"-c search_path={database_schema}"] if database_schema else []),
                ]
            ),
        }
    )

    # Every request runs in its own thread, so it cannot reuse a connection that belongs to a thread,
    # and a new secure connection costs about 50 ms. The web server (gunicorn.conf.py) therefore keeps
    # a few open for all requests. The staging database accepts 79 in total, and during a release the
    # old and the new copies run together: 2 releases x 2 copies x 2 workers x 8 = 64 at most.
    if env_bool("DATABASE_POOL", False):
        DATABASES["default"]["CONN_MAX_AGE"] = 0  # The pool decides how long a connection lives.
        DATABASES["default"]["OPTIONS"]["pool"] = {
            "min_size": 1,
            "max_size": int(os.getenv("DATABASE_POOL_SIZE", "8")),
            "timeout": 10,
            "max_idle": 300,
            "max_lifetime": 1800,
        }

configure_celery_history(DATABASES)

CACHES = {
    "default": {
        "BACKEND": "amaris_cms.cache.ResilientRedisCache",
        "LOCATION": os.getenv("DJANGO_CACHE_URL", "redis://redis_cache:6379/0"),
        "TIMEOUT": int(os.getenv("DJANGO_CACHE_DEFAULT_TIMEOUT", "300")),
        "KEY_PREFIX": os.getenv("DJANGO_CACHE_KEY_PREFIX", "amaris"),
        "OPTIONS": {
            "socket_connect_timeout": 1,
            "socket_timeout": 1,
            "max_connections": int(os.getenv("DJANGO_CACHE_MAX_CONNECTIONS", "30")),
        },
    },
    "public_content": {
        "BACKEND": "amaris_cms.cache.ResilientRedisCache",
        "LOCATION": os.getenv("DJANGO_PUBLIC_CACHE_URL", "redis://redis_cache:6379/1"),
        "TIMEOUT": int(os.getenv("DJANGO_CACHE_DEFAULT_TIMEOUT", "300")),
        "KEY_PREFIX": os.getenv("DJANGO_PUBLIC_CACHE_KEY_PREFIX", "amaris-public"),
        "OPTIONS": {
            "socket_connect_timeout": 1,
            "socket_timeout": 1,
            "max_connections": int(os.getenv("DJANGO_CACHE_MAX_CONNECTIONS", "30")),
        },
    },
}
PUBLIC_CONTENT_CACHE_SECONDS = int(os.getenv("PUBLIC_CONTENT_CACHE_SECONDS", "300"))
SITE_BOOTSTRAP_CACHE_SECONDS = int(os.getenv("SITE_BOOTSTRAP_CACHE_SECONDS", "60"))
# Private shared frontend-to-backend secret; absence disables all Web Vitals writes.
RUM_INGEST_TOKEN = os.getenv("RUM_INGEST_TOKEN", "")
RUM_PERSIST_ENABLED = env_bool("RUM_PERSIST_ENABLED", False)
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "http://localhost:3000").rstrip("/")

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
# Makes sign-ins for learners whose school uploaded them. Only the backend may hold it, never the website's pages.
SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SECRET_KEY", "")
SUPABASE_AUTH_TIMEOUT_SECONDS = float(os.getenv("SUPABASE_AUTH_TIMEOUT_SECONDS", "4"))
SUPABASE_AUTH_CACHE_SECONDS = int(os.getenv("SUPABASE_AUTH_CACHE_SECONDS", "15"))

ACCEPTANCE_GITHUB_OIDC_ENABLED = env_bool("ACCEPTANCE_GITHUB_OIDC_ENABLED", False)
ACCEPTANCE_GITHUB_AUDIENCE = os.getenv("ACCEPTANCE_GITHUB_AUDIENCE", "amaris-staging")
ACCEPTANCE_GITHUB_REPOSITORY = os.getenv(
    "ACCEPTANCE_GITHUB_REPOSITORY",
    "BETHUELTHIPE/Amaris-Mathematics-Academy",
)
ACCEPTANCE_GITHUB_ENVIRONMENT = os.getenv("ACCEPTANCE_GITHUB_ENVIRONMENT", "staging")
ACCEPTANCE_GITHUB_REF = os.getenv("ACCEPTANCE_GITHUB_REF", "refs/heads/main")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


LANGUAGE_CODE = "en-za"
TIME_ZONE = "Africa/Johannesburg"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

SUPABASE_S3_ENDPOINT_URL = (
    os.getenv("SUPABASE_S3_ENDPOINT_URL")
    or os.getenv("SUPABASE_STORAGE_S3_ENDPOINT")
    or os.getenv("AWS_S3_ENDPOINT_URL")
    or ""
).strip()
SUPABASE_S3_ACCESS_KEY_ID = (
    os.getenv("SUPABASE_S3_ACCESS_KEY_ID")
    or os.getenv("SUPABASE_STORAGE_S3_ACCESS_KEY_ID")
    or (os.getenv("AWS_ACCESS_KEY_ID") if SUPABASE_S3_ENDPOINT_URL else "")
    or ""
).strip()
SUPABASE_S3_SECRET_ACCESS_KEY = (
    os.getenv("SUPABASE_S3_SECRET_ACCESS_KEY")
    or os.getenv("SUPABASE_STORAGE_S3_SECRET_ACCESS_KEY")
    or (os.getenv("AWS_SECRET_ACCESS_KEY") if SUPABASE_S3_ENDPOINT_URL else "")
    or ""
).strip()
SUPABASE_S3_ADMIN_BUCKET = (
    os.getenv("SUPABASE_S3_ADMIN_BUCKET")
    or os.getenv("SUPABASE_STORAGE_BUCKET_NAME")
    or os.getenv("CMS_STORAGE_BUCKET_NAME")
    or ""
).strip()
SUPABASE_S3_STUDENT_BUCKET = (
    os.getenv("SUPABASE_S3_STUDENT_BUCKET")
    or os.getenv("SUPABASE_STUDENT_DOCUMENTS_BUCKET_NAME")
    or os.getenv("STUDENT_STORAGE_BUCKET_NAME")
    or ""
).strip()
_supabase_s3_values = (
    SUPABASE_S3_ENDPOINT_URL,
    SUPABASE_S3_ACCESS_KEY_ID,
    SUPABASE_S3_SECRET_ACCESS_KEY,
    SUPABASE_S3_ADMIN_BUCKET,
    SUPABASE_S3_STUDENT_BUCKET,
)
if env_bool("SUPABASE_S3_REQUIRED", False) or any(_supabase_s3_values):
    if not all(_supabase_s3_values) or not SUPABASE_S3_ENDPOINT_URL.startswith("https://"):
        raise RuntimeError("Both private Supabase S3 buckets, HTTPS endpoint, and server-side S3 keys are required.")
    _s3_options = {
        "endpoint_url": SUPABASE_S3_ENDPOINT_URL,
        "region_name": os.getenv("SUPABASE_S3_REGION", "us-east-1"),
        "access_key": SUPABASE_S3_ACCESS_KEY_ID,
        "secret_key": SUPABASE_S3_SECRET_ACCESS_KEY,
        "addressing_style": "path",
        "signature_version": "s3v4",
        "default_acl": None,
        "querystring_auth": True,
        "querystring_expire": 300,
    }
    STORAGES = {
        "default": {
            "BACKEND": "amaris_cms.storage.SupabaseS3Storage",
            "OPTIONS": {
                **_s3_options,
                "bucket_name": SUPABASE_S3_ADMIN_BUCKET,
                "file_overwrite": False,
                "location": "cms" if env_bool("SUPABASE_STORAGE_ENABLED", False) else "",
            },
        },
        "student_private": {
            "BACKEND": "amaris_cms.storage.SupabaseS3Storage",
            "OPTIONS": {**_s3_options, "bucket_name": SUPABASE_S3_STUDENT_BUCKET, "file_overwrite": True},
        },
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
else:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "student_private": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": MEDIA_ROOT / "student-private", "allow_overwrite": True},
        },
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }

# Recruitment files use the private CMS bucket with a separate local fallback outside public media.
STORAGES["tutor_qualifications"] = (
    STORAGES["default"]
    if _supabase_s3_values[0]
    else {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": BASE_DIR / "private-tutor-qualifications"},
    }
)

ANNOUNCEMENT_AWS_STORAGE_ENABLED = env_bool("AMARIS_ANNOUNCEMENT_AWS_STORAGE_ENABLED", False)
ACADEMY_MEDIA_BUCKET = os.getenv("ACADEMY_MEDIA_BUCKET", "").strip()
ACADEMY_MEDIA_REGION = os.getenv("ACADEMY_MEDIA_REGION", "eu-north-1")
ACADEMY_VIMEO_TOKEN = os.getenv("ACADEMY_VIMEO_TOKEN", "").strip()
ACADEMY_VIMEO_EMBED_DOMAINS = tuple(
    domain.strip().lower() for domain in os.getenv("ACADEMY_VIMEO_EMBED_DOMAINS", "").split(",") if domain.strip()
)
ACADEMY_YOUTUBE_CHANNEL_ID = os.getenv("ACADEMY_YOUTUBE_CHANNEL_ID", "").strip()
ACADEMY_YOUTUBE_CLIENT_ID = os.getenv("ACADEMY_YOUTUBE_CLIENT_ID", "").strip()
ACADEMY_YOUTUBE_CLIENT_SECRET = os.getenv("ACADEMY_YOUTUBE_CLIENT_SECRET", "").strip()
ACADEMY_YOUTUBE_REFRESH_TOKEN = os.getenv("ACADEMY_YOUTUBE_REFRESH_TOKEN", "").strip()
if ACADEMY_MEDIA_BUCKET:
    STORAGES["academy_media"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": ACADEMY_MEDIA_BUCKET,
            "region_name": ACADEMY_MEDIA_REGION,
            "endpoint_url": f"https://s3.{ACADEMY_MEDIA_REGION}.amazonaws.com",
            "addressing_style": "virtual",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 600,
            "file_overwrite": False,
        },
    }

# Files of up to 1 GB go from the browser to the private media bucket. Turn this on once the
# bucket has the upload permissions and clean-up rules in deploy/aws/course-media/staging.yml.
AMARIS_DIRECT_UPLOADS_ENABLED = env_bool("AMARIS_DIRECT_UPLOADS_ENABLED", False)
# Anyone can register, so these keep one account, or many, from filling the bucket.
AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_GB = int(os.getenv("AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_GB", "12"))
AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_FILES = int(os.getenv("AMARIS_DIRECT_UPLOAD_ACCOUNT_DAILY_FILES", "60"))
AMARIS_DIRECT_UPLOAD_SITE_DAILY_GB = int(os.getenv("AMARIS_DIRECT_UPLOAD_SITE_DAILY_GB", "100"))

# Route only new Dashboard Library documents to AWS. Keep the alias configured
# for existing AWS objects even if the write flag is turned off.
AMARIS_TUTOR_LIBRARY_AWS_WRITES = env_bool("AMARIS_TUTOR_LIBRARY_AWS_WRITES", False)
_tutor_library_bucket = os.getenv("AMARIS_TUTOR_LIBRARY_S3_BUCKET", "").strip()
_tutor_library_region = os.getenv("AMARIS_TUTOR_LIBRARY_S3_REGION", "eu-north-1").strip()
if AMARIS_TUTOR_LIBRARY_AWS_WRITES and not _tutor_library_bucket:
    raise RuntimeError("Tutor Library AWS writes require a private AWS S3 bucket.")
if _tutor_library_bucket:
    STORAGES["tutor_library_aws"] = {
        "BACKEND": "amaris_cms.storage.HomeworkPrimaryS3Storage",
        "OPTIONS": {
            "bucket_name": _tutor_library_bucket,
            "region_name": _tutor_library_region,
            "endpoint_url": f"https://s3.{_tutor_library_region}.amazonaws.com",
            "addressing_style": "virtual",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 300,
            "file_overwrite": True,
        },
    }

# Homework is an independent private AWS bucket. Never reuse Supabase endpoint
# or credentials for the AWS primary. The ECS task role supplies AWS credentials.
HOMEWORK_S3_BUCKET = os.getenv("AMARIS_HOMEWORK_S3_BUCKET", "").strip()
HOMEWORK_S3_REGION = os.getenv("AMARIS_HOMEWORK_S3_REGION", "eu-north-1").strip()
STORAGES["homework_primary"] = (
    {
        "BACKEND": "amaris_cms.storage.HomeworkPrimaryS3Storage",
        "OPTIONS": {
            "bucket_name": HOMEWORK_S3_BUCKET,
            "region_name": HOMEWORK_S3_REGION,
            "endpoint_url": f"https://s3.{HOMEWORK_S3_REGION}.amazonaws.com",
            "addressing_style": "virtual",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 300,
            "file_overwrite": True,
            "object_parameters": {"ServerSideEncryption": "AES256"},
        },
    }
    if HOMEWORK_S3_BUCKET
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)

# A local secondary is permissible only in isolated tests/development;
# production replication fails closed when Supabase S3 is not configured.
STORAGES["homework_secondary"] = (
    STORAGES["student_private"]
    if all(_supabase_s3_values)
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)

# Personnel documents use dedicated private tutor stores. Missing cloud
# configuration is a durable delivery failure, never a public/local fallback.
TUTOR_PERSONNEL_ADMIN_EMAIL = os.getenv("TUTOR_PERSONNEL_ADMIN_EMAIL", "").strip()
_tutor_primary = os.getenv("AMARIS_TUTOR_PERSONNEL_S3_BUCKET", "").strip()
_tutor_secondary = os.getenv("SUPABASE_S3_TUTOR_BUCKET", "").strip()
STORAGES["tutor_personnel_primary"] = (
    {
        "BACKEND": "amaris_cms.storage.HomeworkPrimaryS3Storage",
        "OPTIONS": {
            "bucket_name": _tutor_primary,
            "region_name": HOMEWORK_S3_REGION,
            "endpoint_url": f"https://s3.{HOMEWORK_S3_REGION}.amazonaws.com",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "file_overwrite": False,
            "object_parameters": {"ServerSideEncryption": "AES256"},
        },
    }
    if _tutor_primary
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)
STORAGES["tutor_personnel_secondary"] = (
    {
        "BACKEND": "amaris_cms.storage.SupabaseS3Storage",
        "OPTIONS": {**_s3_options, "bucket_name": _tutor_secondary, "file_overwrite": False},
    }
    if _tutor_secondary and all(_supabase_s3_values)
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)

# Copies of the super admin's booking emails hold student details, so they go only to
# a private AWS bucket: their own, or a separate folder in the tutor personnel bucket.
BOOKING_EMAIL_S3_BUCKET = os.getenv("AMARIS_BOOKING_EMAIL_S3_BUCKET", "").strip() or _tutor_primary
STORAGES["booking_emails"] = (
    {
        "BACKEND": "amaris_cms.storage.HomeworkPrimaryS3Storage",
        "OPTIONS": {
            "bucket_name": BOOKING_EMAIL_S3_BUCKET,
            "region_name": HOMEWORK_S3_REGION,
            "endpoint_url": f"https://s3.{HOMEWORK_S3_REGION}.amazonaws.com",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            "file_overwrite": True,
            "object_parameters": {"ServerSideEncryption": "AES256"},
        },
    }
    if BOOKING_EMAIL_S3_BUCKET
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)

# Recorded live classes show children, so they go only to their own private AWS bucket.
LIVE_CLASS_RECORDING_S3_BUCKET = os.getenv("AMARIS_LIVE_CLASS_RECORDING_S3_BUCKET", "").strip()
# Keep this equal to the expiry rule on the bucket, which deletes the videos.
LIVE_CLASS_RECORDING_KEEP_DAYS = int(os.getenv("AMARIS_LIVE_CLASS_RECORDING_KEEP_DAYS", "365"))
STORAGES["live_class_recordings"] = (
    {
        "BACKEND": "amaris_cms.storage.HomeworkPrimaryS3Storage",
        "OPTIONS": {
            "bucket_name": LIVE_CLASS_RECORDING_S3_BUCKET,
            "region_name": HOMEWORK_S3_REGION,
            "endpoint_url": f"https://s3.{HOMEWORK_S3_REGION}.amazonaws.com",
            "addressing_style": "virtual",
            "signature_version": "s3v4",
            "default_acl": None,
            "querystring_auth": True,
            # Long enough to watch a class through; the video player keeps using the same link.
            "querystring_expire": 4 * 60 * 60,
        },
    }
    if LIVE_CLASS_RECORDING_S3_BUCKET
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)

# Students are asked to agree to recording only while the videos can be saved.
LIVE_CLASS_RECORDING_ENABLED = bool(
    env_bool("AMARIS_LIVE_CLASS_RECORDING_ENABLED", False) and LIVE_CLASS_RECORDING_S3_BUCKET
)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

STORAGES["student_data"] = STORAGES["student_private"]
STORAGES["student_documents"] = STORAGES["student_private"]

REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 24,
    "DEFAULT_THROTTLE_CLASSES": [
        "content.throttles.VisitorThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    # The gateway adds the visitor's address last. Anything before it could be made up to dodge a limit.
    "NUM_PROXIES": 1,
    # Limits for visitors count per internet address, and a whole school often shares one.
    "DEFAULT_THROTTLE_RATES": {
        "anon": "600/hour",
        "public_read": "6000/hour",
        "user": "1000/hour",
        "enquiries": "60/hour",
        "enquiries_per_email": "5/hour",
        "public_courses": "6000/hour",
        "assistant": "30/hour",
        "assistant_voice": "300/hour",
        "student_presence": "600/hour",
        "student_support": "30/hour",
        "video_requests": "20/hour",
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Amaris Mathematics Academy Content API",
    "DESCRIPTION": "Published website, course and learning-content API.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # The list of every API address is for staff only.
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAdminUser"],
    "ENUM_NAME_OVERRIDES": {
        "UploadProviderEnum": "content.tutor_media_views.UPLOAD_PROVIDERS",
        "RegisteredCurriculumEnum": "content.models.CURRICULUM_CHOICES",
        "LiveClassSubjectEnum": "content.models.TutorAvailabilitySlot.Subject",
        "SchoolSharingStatusEnum": "content.school_account_models.SchoolLearner.Status",
    },
}

CORS_ALLOWED_ORIGINS = env_list(
    "CORS_ALLOWED_ORIGINS",
    "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site",
)
CORS_ALLOW_CREDENTIALS = False

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/1")
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_WORKER_SEND_TASK_EVENTS = True
CELERY_TASK_SEND_SENT_EVENT = True
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_MAX_TASKS_PER_CHILD = int(os.getenv("CELERY_WORKER_MAX_TASKS_PER_CHILD", "500"))
CELERY_WORKER_MAX_MEMORY_PER_CHILD = int(os.getenv("CELERY_WORKER_MAX_MEMORY_PER_CHILD_KB", "350000"))
CELERY_WORKER_CANCEL_LONG_RUNNING_TASKS_ON_CONNECTION_LOSS = True
CELERY_BROKER_POOL_LIMIT = int(os.getenv("CELERY_BROKER_POOL_LIMIT", "10"))
CELERY_RESULT_EXPIRES = int(os.getenv("CELERY_RESULT_EXPIRES_SECONDS", "86400"))
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_PUBLISH_RETRY = True
CELERY_TASK_PUBLISH_RETRY_POLICY = {
    "max_retries": 5,
    "interval_start": 0,
    "interval_step": 1,
    "interval_max": 5,
}
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "visibility_timeout": 3600,
    "socket_connect_timeout": 5,
    "socket_timeout": 10,
    "retry_on_timeout": True,
    "max_retries": 6,
}
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {
    "retry_policy": {
        "timeout": 5.0,
        "max_retries": 6,
        "interval_start": 0,
        "interval_step": 1,
        "interval_max": 10,
    }
}
CELERY_TASK_SOFT_TIME_LIMIT = 25 * 60
CELERY_TASK_TIME_LIMIT = 30 * 60
EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER") or os.getenv("GMAIL_USER") or os.getenv("GMAIL_EMAIL", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT_SECONDS", "10"))
TUTOR_BANK_FERNET_KEY = os.getenv("TUTOR_BANK_FERNET_KEY", "")
TUTOR_MANUAL_EFT_RECORDING_ENABLED = env_bool("TUTOR_MANUAL_EFT_RECORDING_ENABLED", False)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Amaris Mathematics Academy <no-reply@example.invalid>")
SERVER_EMAIL = os.getenv("SERVER_EMAIL", DEFAULT_FROM_EMAIL)

AI_ENQUIRY_AUTOREPLY_ENABLED = env_bool("AI_ENQUIRY_AUTOREPLY_ENABLED", True)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY") or os.getenv("OPENAI_KEY") or os.getenv("OPENAI_APIKEY", "")
# The website assistant needs a documented OpenAI API model, not a ChatGPT-only alias.
# Map legacy configured aliases to a supported model without exposing API credentials.
OPENAI_ENQUIRY_MODEL = os.getenv("OPENAI_ENQUIRY_MODEL", "gpt-4.1-mini").strip()
OPENAI_ENQUIRY_TIMEOUT_SECONDS = float(os.getenv("OPENAI_ENQUIRY_TIMEOUT_SECONDS", "10"))
if OPENAI_ENQUIRY_MODEL in {"gpt-5.6-luna", "gpt-6-luna"}:
    OPENAI_ENQUIRY_MODEL = "gpt-4.1-mini"
OPENAI_ASSISTANT_MODEL = os.getenv("OPENAI_ASSISTANT_MODEL", OPENAI_ENQUIRY_MODEL).strip()
if OPENAI_ASSISTANT_MODEL in {"gpt-5.6-luna", "gpt-6-luna"}:
    OPENAI_ASSISTANT_MODEL = "gpt-4.1-mini"
OPENAI_ASSISTANT_TIMEOUT_SECONDS = float(os.getenv("OPENAI_ASSISTANT_TIMEOUT_SECONDS", "10"))

# Off until the academy is ready to email parents. Their details are collected either way.
AMARIS_PARENT_REPORTS_ENABLED = env_bool("AMARIS_PARENT_REPORTS_ENABLED", False)
# Gmail stops at about 500 emails a day for the whole website, so schools' uploads may use only a part of them.
AMARIS_SCHOOL_EMAILS_PER_DAY = int(os.getenv("AMARIS_SCHOOL_EMAILS_PER_DAY", "300"))

CELERY_BEAT_SCHEDULE = {
    **(
        {
            "send-classroom-watch-notices": {
                "task": "content.tasks.deliver_math_lesson_notices",
                "schedule": 300.0,
                "options": {"queue": "notifications"},
            }
        }
        if os.getenv("AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED", "").lower() == "true"
        else {}
    ),
    "remind-tutors-to-upload-recordings": {
        "task": "content.tasks.remind_tutors_to_upload_recordings",
        "schedule": 300.0,
        "options": {"queue": "notifications"},
    },
    "deliver-tutor-personnel-forms": {
        "task": "content.tasks.deliver_tutor_personnel_forms",
        "schedule": 60.0,
        "options": {"queue": "notifications"},
    },
    "replicate-private-homework": {
        "task": "content.tasks.replicate_private_homework",
        "schedule": 300.0,
        "options": {"queue": "notifications"},
    },
    "reconcile-tutor-earnings": {
        "task": "content.tutor_finance_tasks.reconcile_tutor_earnings",
        "schedule": 600.0,
    },
    "email-tutor-payout-receipts": {
        "task": "content.tutor_finance_tasks.email_tutor_payout_receipt",
        "schedule": 60.0,
        "options": {"queue": "notifications"},
    },
    "deliver-tutor-monthly-reports": {
        "task": "content.tutor_finance_tasks.deliver_tutor_monthly_reports",
        "schedule": 3600.0,
        "options": {"queue": "notifications"},
    },
    "deliver-parent-reports": {
        "task": "content.parent_report_tasks.deliver_parent_reports",
        "schedule": 300.0,
        "options": {"queue": "notifications"},
    },
    "deliver-tutor-application-admin-notices": {
        "task": "content.tasks.deliver_tutor_application_admin_notices",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "deliver-tutor-application-acknowledgements": {
        "task": "content.tasks.deliver_tutor_application_acknowledgements",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "deliver-enquiry-replies": {
        "task": "content.tasks.deliver_enquiry_replies",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "publish-scheduled-content": {
        "task": "content.tasks.publish_scheduled_content",
        "schedule": 60.0,
    },
    "reconcile-verified-payments": {
        "task": "content.tasks.reconcile_payments",
        "schedule": 300.0,
    },
    "archive-issued-invoices": {
        "task": "content.tasks.archive_missing_invoice_pdfs",
        "schedule": 120.0,
        "options": {"queue": "notifications"},
    },
    "deliver-transactional-email": {
        "task": "content.tasks.deliver_transactional_email",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "deliver-live-class-confirmation": {
        "task": "content.tasks.deliver_live_class_confirmation",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "deliver-live-class-requests": {
        "task": "content.tasks.deliver_live_class_requests",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "deliver-changed-zoom-links": {
        "task": "content.tasks.deliver_changed_zoom_links",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "assign-school-tutors": {
        "task": "content.school_account_tasks.assign_school_tutors",
        "schedule": 300.0,
        "options": {"queue": "notifications"},
    },
    "deliver-school-emails": {
        "task": "content.school_account_tasks.deliver_school_emails",
        "schedule": 60.0,
        "options": {"queue": "notifications"},
    },
    "deliver-student-alerts": {
        "task": "content.tasks.deliver_student_alerts",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "alert-payfast-payments": {
        "task": "content.tasks.alert_payfast_payments",
        "schedule": 600.0,
        "options": {"queue": "notifications"},
    },
    "deliver-booking-admin-emails": {
        "task": "content.tasks.deliver_booking_admin_emails",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "deliver-live-class-reminder": {
        "task": "content.tasks.deliver_live_class_reminder",
        "schedule": 60.0,
        "options": {"queue": "notifications"},
    },
    "expire-live-class-holds": {
        "task": "content.tasks.expire_live_class_holds",
        "schedule": 300.0,
    },
    "deliver-video-request-notifications": {
        "task": "content.tasks.deliver_video_request_notifications",
        "schedule": 30.0,
        "options": {"queue": "notifications"},
    },
    "expire-unpaid-video-requests": {
        "task": "content.tasks.expire_unpaid_video_requests",
        "schedule": 300.0,
    },
}


# A lightweight, two-container external deployment intentionally processes only
# notifications. Do not let its singleton Beat publish critical/default jobs:
# those queues require separate existing infrastructure and would build up.
def _is_notifications_schedule_entry(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    options = entry.get("options")
    return isinstance(options, dict) and options.get("queue") == "notifications"


if env_bool("CELERY_NOTIFICATIONS_ONLY_BEAT", False):
    CELERY_BEAT_SCHEDULE = {
        name: entry for name, entry in CELERY_BEAT_SCHEDULE.items() if _is_notifications_schedule_entry(entry)
    }


SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
CSRF_FAILURE_VIEW = "amaris_cms.error_views.error_403"
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG

JAZZMIN_SETTINGS = {
    "site_title": "Amaris Academy Admin",
    "site_header": "Amaris Mathematics Academy",
    "site_brand": "Amaris Admin",
    "site_logo": "content/amaris-icon.png",
    "login_logo": "content/amaris-icon.png",
    "site_icon": "content/amaris-icon.png",
    "site_logo_classes": "",
    "welcome_sign": "Sign in to Amaris Admin",
    "copyright": "Amaris Mathematics Academy",
    "search_model": ["content.StudentRecord", "content.Course", "content.ContactEnquiry"],
    "topmenu_links": [
        {
            "name": "View website",
            "url": PUBLIC_SITE_URL,
            "new_window": True,
        },
    ],
    "show_sidebar": True,
    "navigation_expanded": False,
    "custom_css": "content/admin-workspace.css",
    "custom_js": "content/admin-workspace.js",
    "use_google_fonts_cdn": False,
    # The menu groups and their order are in content/templatetags/admin_workspace.py.
    "icons": {
        "content.SiteSettings": "fas fa-sliders-h",
        "content.NavigationItem": "fas fa-bars",
        "content.Page": "fas fa-file-alt",
        "content.PageSection": "fas fa-layer-group",
        "content.CourseCategory": "fas fa-folder-open",
        "content.Course": "fas fa-graduation-cap",
        "content.CourseModule": "fas fa-list-ol",
        "content.Lesson": "fas fa-chalkboard-teacher",
        "content.VideoAsset": "fas fa-video",
        "content.ResourceAsset": "fas fa-file-download",
        "content.PricingPlan": "fas fa-tags",
        "content.Testimonial": "fas fa-comment-dots",
        "content.FAQ": "fas fa-question-circle",
        "content.Announcement": "fas fa-bullhorn",
        "content.ContactEnquiry": "fas fa-inbox",
        "content.StudentRecord": "fas fa-user-graduate",
        "content.SchoolTeacher": "fas fa-chalkboard-teacher",
        "content.School": "fas fa-school",
        "content.SchoolAccount": "fas fa-chalkboard-teacher",
        "content.Enrollment": "fas fa-user-check",
        "content.LiveClassBooking": "fas fa-calendar-check",
        "content.BookingAdminEmail": "fas fa-envelope-open-text",
        "content.VideoRequest": "fas fa-video",
        "content.Payment": "fas fa-credit-card",
        "content.PaymentWebhookEvent": "fas fa-exchange-alt",
        "content.Invoice": "fas fa-file-invoice",
        "content.NotificationOutbox": "fas fa-envelope",
        "content.StudentAlert": "fas fa-bell",
        "content.ParentContact": "fas fa-user-friends",
        "content.ProgressReport": "fas fa-file-alt",
        "content.PaymentReconciliationRun": "fas fa-sync-alt",
        "content.AnnouncementMedia": "fas fa-photo-video",
        "content.LibraryResource": "fas fa-book",
        "content.LiveClassRecording": "fas fa-film",
        "content.MathActivityReview": "fas fa-check-double",
        "content.MathCorrectionReadyNotice": "fas fa-envelope-open",
        "content.ServiceTicket": "fas fa-ticket-alt",
        "content.TutorAcademicRecord": "fas fa-clipboard-list",
        "content.TutorApplication": "fas fa-user-plus",
        "content.TutorApplicationDocument": "fas fa-paperclip",
        "content.TutorAvailabilitySlot": "fas fa-clock",
        "content.TutorContract": "fas fa-file-signature",
        "content.TutorCourseAssignment": "fas fa-link",
        "content.TutorEarning": "fas fa-coins",
        "content.TutorMonthlyReport": "fas fa-chart-bar",
        "content.TutorPaymentProfile": "fas fa-university",
        "content.TutorPayout": "fas fa-money-check-alt",
        "content.TutorPersonnelRecord": "fas fa-id-card",
        "content.TutorTeachingScope": "fas fa-user-shield",
        "content.TutorZoomPresence": "fas fa-headset",
        "content.VideoRequestDocument": "fas fa-paperclip",
        "content.WebVitalBucket": "fas fa-tachometer-alt",
        "content.YouTubeLessonCopy": "fab fa-youtube",
        "marketing.CampaignBrief": "fas fa-pen-nib",
        "student_support.StudentSupportThread": "fas fa-comments",
        "student_support.StudentSupportTurn": "fas fa-comment",
        "auth.User": "fas fa-user-cog",
        "auth.Group": "fas fa-users-cog",
    },
    "related_modal_active": True,
    "changeform_format": "horizontal_tabs",
}

JAZZMIN_UI_TWEAKS = {
    "navbar_small_text": False,
    "footer_small_text": True,
    "body_small_text": False,
    "brand_small_text": False,
    "accent": False,
    "navbar": "navbar-white navbar-light",
    "navbar_fixed": True,
    "sidebar": "sidebar-dark-primary",
    "sidebar_fixed": True,
    "sidebar_nav_child_indent": True,
    "sidebar_nav_compact_style": True,
    # "default" has no web font of its own. The website has one light look, so the admin has no dark theme.
    "theme": "default",
    "button_classes": {
        "primary": "btn-primary",
        "secondary": "btn-outline-secondary",
        "info": "btn-outline-primary",
        "warning": "btn-warning",
        "danger": "btn-outline-danger",
        "success": "btn-primary",
    },
}


if not DEBUG:
    from .error_logging import LOGGING  # noqa: F401

# Native AWS consoles use the ECS region. Private proxy URLs are server-side only.
AMARIS_ADMIN_AWS_REGION = os.getenv(
    "AMARIS_ADMIN_AWS_REGION", os.getenv("AWS_REGION", "") if os.getenv("ECS_CONTAINER_METADATA_URI_V4") else ""
).strip()
MONITORING_CONSOLE_ENABLED = env_bool("MONITORING_CONSOLE_ENABLED", False)
# Optional authenticated Airflow UI; no server-side URL fetch or credential forwarding.
AIRFLOW_DASHBOARD_DATABASE_URL = os.getenv("AIRFLOW_DASHBOARD_DATABASE_URL", "").strip()
AIRFLOW_UI_ENABLED = env_bool("AIRFLOW_UI_ENABLED")
AIRFLOW_UI_URL = os.getenv("AIRFLOW_UI_URL", "")

MONITORING_GRAFANA_URL = os.getenv("MONITORING_GRAFANA_URL", "").rstrip("/")
MONITORING_PROMETHEUS_URL = os.getenv("MONITORING_PROMETHEUS_URL", "").rstrip("/")
MONITORING_FLOWER_URL = os.getenv("MONITORING_FLOWER_URL", "").rstrip("/")

# Airflow 3 read-only API integration. Credentials never reach browser responses.
# Remains OFF until private HTTPS connectivity and a least-privilege token exist.
AIRFLOW_MONITORING_ENABLED = env_bool("AIRFLOW_MONITORING_ENABLED", False)
AIRFLOW_API_BASE_URL = os.getenv("AIRFLOW_API_BASE_URL", "").rstrip("/")
AIRFLOW_API_TOKEN = os.getenv("AIRFLOW_API_TOKEN", "")
AIRFLOW_API_CA_CERT_FILE = os.getenv("AIRFLOW_API_CA_CERT_FILE", "")
AIRFLOW_MONITORED_DAGS = env_list("AIRFLOW_MONITORED_DAGS", "amaris_service_health")
MONITORING_FLOWER_BASIC_AUTH = os.getenv("MONITORING_FLOWER_BASIC_AUTH", "")
# Private AI tutoring is deliberately opt-in and separately credentialed.
AMARIS_MATH_TUTOR_PRESENCE_ENABLED = os.getenv("AMARIS_MATH_TUTOR_PRESENCE_ENABLED", "").lower() == "true"
AMARIS_MATH_CLASSROOM_WATCH_ENABLED = os.getenv("AMARIS_MATH_CLASSROOM_WATCH_ENABLED", "").lower() == "true"
AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED = (
    os.getenv("AMARIS_MATH_CLASSROOM_WATCH_EMAILS_ENABLED", "").lower() == "true"
)
AMARIS_MATH_CLASSROOM_ORIGIN = os.getenv("AMARIS_MATH_CLASSROOM_ORIGIN", "")
AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED = env_bool("AMARIS_MATH_CORRECTION_READY_EMAILS_ENABLED", False)
AMARIS_MATH_CORRECTION_ADMIN_EMAIL = os.getenv("AMARIS_MATH_CORRECTION_ADMIN_EMAIL", "").strip()
AMARIS_MATH_TUTOR_ENABLED = os.getenv("AMARIS_MATH_TUTOR_ENABLED", "").lower() == "true"
AMARIS_MATH_REFERENCE_DB = os.getenv("AMARIS_MATH_REFERENCE_DB", "").strip()
# Claude writes the Tutor's answers. OpenAI is the backup, and the only voice.
AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY = os.getenv("AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY", "")
AMARIS_MATH_TUTOR_CLAUDE_MODEL = os.getenv("AMARIS_MATH_TUTOR_CLAUDE_MODEL", "claude-sonnet-5-6")
AMARIS_MATH_TUTOR_CLAUDE_EXPERT_MODEL = os.getenv("AMARIS_MATH_TUTOR_CLAUDE_EXPERT_MODEL", "claude-opus-5-6")
AMARIS_MATH_TUTOR_API_KEY = os.getenv("AMARIS_MATH_TUTOR_API_KEY", "")
AMARIS_MATH_TUTOR_MODEL = os.getenv("AMARIS_MATH_TUTOR_MODEL", "gpt-5-mini")
AMARIS_MATH_TUTOR_SPEECH_MODEL = os.getenv("AMARIS_MATH_TUTOR_SPEECH_MODEL", "")
AMARIS_MATH_TOPIC_LESSONS_ENABLED = env_bool("AMARIS_MATH_TOPIC_LESSONS_ENABLED", False)
AMARIS_MATH_VERIFIED_CORRECTION_ENABLED = env_bool("AMARIS_MATH_VERIFIED_CORRECTION_ENABLED", False)
AMARIS_MATH_TUTOR_VOICE = os.getenv("AMARIS_MATH_TUTOR_VOICE", "marin")

# The fastest Claude model answers Amaris Assistant, student support and contact enquiries. OpenAI is the backup.
AMARIS_ASSISTANT_ANTHROPIC_API_KEY = (
    os.getenv("AMARIS_ASSISTANT_ANTHROPIC_API_KEY") or AMARIS_MATH_TUTOR_ANTHROPIC_API_KEY
)
AMARIS_ASSISTANT_CLAUDE_MODEL = os.getenv("AMARIS_ASSISTANT_CLAUDE_MODEL", "claude-haiku-5-5")
# The website stops waiting after 20 seconds, so this and the backup's 10 seconds must fit inside that.
AMARIS_ASSISTANT_CLAUDE_TIMEOUT_SECONDS = float(os.getenv("AMARIS_ASSISTANT_CLAUDE_TIMEOUT_SECONDS", "8"))
# The Amaris voice speaks the answers. Empty means the browser's own voice. See voice/README.md.
AMARIS_ASSISTANT_VOICE_URL = os.getenv("AMARIS_ASSISTANT_VOICE_URL", "").strip().rstrip("/")

CACHES["math_tutor_quota"] = {
    "BACKEND": "django.core.cache.backends.redis.RedisCache",
    "LOCATION": os.getenv("DJANGO_CACHE_URL", "redis://redis_cache:6379/0"),
    "KEY_PREFIX": f"{CACHES['default']['KEY_PREFIX']}-private-ai",
    "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1, "max_connections": 8},
}

AMARIS_MATH_TUTOR_S3_BUCKET = os.getenv("AMARIS_MATH_TUTOR_S3_BUCKET", "")
AMARIS_MATH_TUTOR_S3_REGION = os.getenv("AMARIS_MATH_TUTOR_S3_REGION", "eu-north-1")

# Separate routing allows old Supabase paths to remain readable while new
# student request attachments use the AWS primary once its IAM is verified.
AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS = env_bool("AMARIS_VIDEO_REQUEST_DOCUMENTS_AWS", False)
_video_request_bucket = os.getenv("AMARIS_VIDEO_REQUEST_DOCUMENTS_S3_BUCKET", "").strip()
STORAGES["video_request_documents_aws"] = (
    {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": _video_request_bucket,
            "region_name": AMARIS_MATH_TUTOR_S3_REGION,
            "default_acl": None,
            "querystring_auth": True,
            "file_overwrite": True,
            "object_parameters": {"ServerSideEncryption": "AES256"},
        },
    }
    if _video_request_bucket
    else {"BACKEND": "amaris_cms.storage.UnconfiguredHomeworkStorage"}
)

AMARIS_MATH_ACTIVITY_ENABLED = env_bool("AMARIS_MATH_ACTIVITY_ENABLED", False)
AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED = os.getenv("AMARIS_MATH_GUARDIAN_NOMINATION_ENABLED", "").lower() == "true"
AMARIS_MATH_GUARDIAN_REPORTS_ENABLED = os.getenv("AMARIS_MATH_GUARDIAN_REPORTS_ENABLED", "").lower() == "true"
