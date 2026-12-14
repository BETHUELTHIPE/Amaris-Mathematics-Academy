import os
import secrets
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent


# ECS injects runtime configuration through environment variables and task secrets.
load_dotenv(BASE_DIR / ".env", override=False)
load_dotenv(BASE_DIR.parent / ".env", override=False)


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [value.strip() for value in os.getenv(name, default).split(",") if value.strip()]


DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if not SECRET_KEY and not DEBUG:
    raise RuntimeError("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is false.")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_urlsafe(64)

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "jazzmin",
    "amaris_cms.admin_config.AmarisAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "django_prometheus",
    "corsheaders",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "storages",
    "content",
    "school_portal.apps.SchoolPortalConfig",
    "school_backups.apps.SchoolBackupsConfig",
    "django_otp",
    "django_otp.plugins.otp_totp",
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
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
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

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=int(os.getenv("DATABASE_CONN_MAX_AGE", "600")),
        conn_health_checks=True,
        ssl_require=env_bool("DATABASE_SSL_REQUIRED", False),
    )
}
if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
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
                ]
            ),
        }
    )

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
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "http://localhost:3000").rstrip("/")

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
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

CMS_STORAGE_BUCKET_NAME = os.getenv("CMS_STORAGE_BUCKET_NAME") or os.getenv("AWS_STORAGE_BUCKET_NAME", "")
STUDENT_STORAGE_BUCKET_NAME = os.getenv("STUDENT_STORAGE_BUCKET_NAME", "")
AWS_S3_ENDPOINT_URL = os.getenv("AWS_S3_ENDPOINT_URL", "")
AWS_S3_REGION_NAME = os.getenv("AWS_S3_REGION_NAME", "us-east-1")
AWS_S3_ADDRESSING_STYLE = os.getenv(
    "AWS_S3_ADDRESSING_STYLE",
    "path" if AWS_S3_ENDPOINT_URL else "",
)

if CMS_STORAGE_BUCKET_NAME and STUDENT_STORAGE_BUCKET_NAME:
    s3_common_options = {
        "region_name": AWS_S3_REGION_NAME,
        "default_acl": None,
        "querystring_auth": True,
        "file_overwrite": False,
        "signature_version": "s3v4",
    }
    if AWS_S3_ENDPOINT_URL:
        s3_common_options["endpoint_url"] = AWS_S3_ENDPOINT_URL
    if AWS_S3_ADDRESSING_STYLE:
        s3_common_options["addressing_style"] = AWS_S3_ADDRESSING_STYLE

    STORAGES = {
        # Django Admin/CMS uploads: branding, pages, course media, resources, testimonials.
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                **s3_common_options,
                "bucket_name": CMS_STORAGE_BUCKET_NAME,
            },
        },
        # Student-owned/generated documents must opt in to this named storage.
        "student_data": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                **s3_common_options,
                "bucket_name": STUDENT_STORAGE_BUCKET_NAME,
            },
        },
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }
else:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "student_data": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {
                "location": BASE_DIR / "media" / "student-data",
                "base_url": f"{MEDIA_URL}student-data/",
            },
        },
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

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
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {"anon": "120/hour", "user": "1000/hour", "enquiries": "5/hour", "assistant": "30/hour"},
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Amaris Mathematics Academy Content API",
    "DESCRIPTION": "Published website, course and learning-content API.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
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
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Amaris Mathematics Academy <no-reply@example.invalid>")
SERVER_EMAIL = os.getenv("SERVER_EMAIL", DEFAULT_FROM_EMAIL)

AI_ENQUIRY_AUTOREPLY_ENABLED = env_bool("AI_ENQUIRY_AUTOREPLY_ENABLED", True)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY") or os.getenv("OPENAI_KEY") or os.getenv("OPENAI_APIKEY", "")
OPENAI_ENQUIRY_MODEL = os.getenv("OPENAI_ENQUIRY_MODEL", "gpt-5.6-luna")
OPENAI_ENQUIRY_TIMEOUT_SECONDS = float(os.getenv("OPENAI_ENQUIRY_TIMEOUT_SECONDS", "10"))
OPENAI_ASSISTANT_MODEL = os.getenv("OPENAI_ASSISTANT_MODEL", OPENAI_ENQUIRY_MODEL)
OPENAI_ASSISTANT_TIMEOUT_SECONDS = float(os.getenv("OPENAI_ASSISTANT_TIMEOUT_SECONDS", "10"))

CELERY_BEAT_SCHEDULE = {
    "publish-scheduled-content": {
        "task": "content.tasks.publish_scheduled_content",
        "schedule": 60.0,
    },
    "reconcile-verified-payments": {
        "task": "content.tasks.reconcile_payments",
        "schedule": 300.0,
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
    "deliver-live-class-reminder": {
        "task": "content.tasks.deliver_live_class_reminder",
        "schedule": 60.0,
        "options": {"queue": "notifications"},
    },
    "expire-live-class-holds": {
        "task": "content.tasks.expire_live_class_holds",
        "schedule": 300.0,
    },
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
    "site_brand": "Amaris Academy",
    "welcome_sign": "Content and learning operations",
    "copyright": "Amaris Mathematics Academy",
    "search_model": ["content.Course", "content.Lesson", "content.ContactEnquiry"],
    "topmenu_links": [
        {
            "name": "View website",
            "url": "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site",
            "new_window": True,
        },
        {"model": "content.course"},
        {"model": "content.contactenquiry"},
    ],
    "show_sidebar": True,
    "navigation_expanded": True,
    "order_with_respect_to": [
        "content",
        "content.sitesettings",
        "content.navigationitem",
        "content.page",
        "content.pagesection",
        "content.coursecategory",
        "content.course",
        "content.coursemodule",
        "content.lesson",
        "content.videoasset",
        "content.resourceasset",
        "content.pricingplan",
        "content.testimonial",
        "content.faq",
        "content.announcement",
        "content.contactenquiry",
        "content.studentrecord",
        "content.enrollment",
        "content.payment",
        "content.paymentreconciliationrun",
    ],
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
        "content.Enrollment": "fas fa-user-check",
        "content.Payment": "fas fa-credit-card",
        "content.PaymentReconciliationRun": "fas fa-sync-alt",
    },
    "related_modal_active": True,
    "changeform_format": "horizontal_tabs",
}

JAZZMIN_UI_TWEAKS = {
    "navbar_small_text": False,
    "footer_small_text": True,
    "body_small_text": False,
    "brand_small_text": False,
    "brand_colour": "navbar-navy",
    "accent": "accent-warning",
    "navbar": "navbar-navy navbar-dark",
    "sidebar": "sidebar-dark-navy",
    "sidebar_nav_child_indent": True,
    "sidebar_nav_compact_style": True,
    "theme": "flatly",
    "dark_mode_theme": "darkly",
    "button_classes": {
        "primary": "btn-primary",
        "secondary": "btn-outline-secondary",
        "info": "btn-info",
        "warning": "btn-warning",
        "danger": "btn-danger",
        "success": "btn-success",
    },
}


# Private monitoring consoles. These URLs are server-side only.
MONITORING_CONSOLE_ENABLED = env_bool("MONITORING_CONSOLE_ENABLED", False)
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

# School onboarding is not exposed until private storage and the staging flow are verified.
SCHOOLS_ACTIVITY_ENABLED = env_bool("SCHOOLS_ACTIVITY_ENABLED", False)
SCHOOLS_ACTIVITY_DATA_REGION = os.getenv("SCHOOLS_ACTIVITY_DATA_REGION", "")
SCHOOLS_ACTIVITY_RESIDENCY_VERIFIED = env_bool("SCHOOLS_ACTIVITY_RESIDENCY_VERIFIED", False)
SCHOOLS_SYNTHETIC_ACTIVITY_ONLY = env_bool("SCHOOLS_SYNTHETIC_ACTIVITY_ONLY", False)
SCHOOLS_ACADEMY_ENABLED = env_bool("SCHOOLS_ACADEMY_ENABLED", False)
SCHOOLS_ACADEMY_SYNTHETIC_ONLY = env_bool("SCHOOLS_ACADEMY_SYNTHETIC_ONLY", True)
SCHOOLS_ACADEMY_RESIDENCY_VERIFIED = env_bool("SCHOOLS_ACADEMY_RESIDENCY_VERIFIED", False)
SCHOOLS_ACADEMY_VIDEO_REGION = os.getenv("SCHOOLS_ACADEMY_VIDEO_REGION", "eu-north-1")
SCHOOLS_ACADEMY_VIDEO_BUCKET = os.getenv("SCHOOLS_ACADEMY_VIDEO_BUCKET", "")
SCHOOLS_ACADEMY_VIDEO_OWNER = os.getenv("SCHOOLS_ACADEMY_VIDEO_OWNER", "")
SCHOOLS_SECTOR_PRICING_ENABLED = env_bool("SCHOOLS_SECTOR_PRICING_ENABLED", False)
SCHOOLS_PORTAL_ENABLED = env_bool("SCHOOLS_PORTAL_ENABLED", False)
UPLOAD_RETENTION_DAYS = int(os.environ["UPLOAD_RETENTION_DAYS"]) if os.getenv("UPLOAD_RETENTION_DAYS") else None
_school_upload_bucket = os.getenv("SCHOOLS_UPLOAD_BUCKET", "")
_school_upload_kms_key = os.getenv("SCHOOLS_UPLOAD_KMS_KEY", "")
if _school_upload_bucket and _school_upload_kms_key:
    STORAGES["uploads"] = {
        "BACKEND": "school_portal.storage.PrivateSchoolUploads",
        "OPTIONS": {
            "bucket_name": _school_upload_bucket,
            "region_name": "eu-north-1",
            "endpoint_url": "https://s3.eu-north-1.amazonaws.com",
            "addressing_style": "virtual",
            "signature_version": "s3v4",
            "location": "",
            "custom_domain": None,
            "cloudfront_signer": None,
            # Do not pick up the separate CMS storage's access key or profile.
            # The ECS task must not inject AWS_ACCESS_KEY_ID/SECRET or a profile.
            "access_key": None,
            "secret_key": None,
            "security_token": None,
            "session_profile": None,
            "default_acl": None,
            "querystring_auth": True,
            "querystring_expire": 300,
            "object_parameters": {
                "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": _school_upload_kms_key,
                "CacheControl": "private, no-store",
            },
        },
    }
SCHOOLS_PORTAL_ORIGIN = os.getenv("SCHOOLS_PORTAL_ORIGIN", "")
SCHOOLS_PORTAL_EMAIL_ENABLED = env_bool("SCHOOLS_PORTAL_EMAIL_ENABLED", False)
SCHOOLS_DEPLOYMENT_ENV = os.getenv("SCHOOLS_DEPLOYMENT_ENV", "")
SCHOOLS_PAYFAST_SANDBOX = {
    "enabled": env_bool("SCHOOLS_PAYFAST_SANDBOX_ENABLED", False),
    "merchant_id": os.getenv("SCHOOLS_PAYFAST_SANDBOX_MERCHANT_ID", ""),
    "merchant_key": os.getenv("SCHOOLS_PAYFAST_SANDBOX_MERCHANT_KEY", ""),
    "passphrase": os.getenv("SCHOOLS_PAYFAST_SANDBOX_PASSPHRASE", ""),
    "sources": env_list("SCHOOLS_PAYFAST_SANDBOX_SOURCES"),
    "trusted_proxies": env_list("SCHOOLS_PAYFAST_TRUSTED_PROXIES"),
}
CELERY_TASK_ROUTES = {**globals().get("CELERY_TASK_ROUTES", {}), "school_portal.*": {"queue": "school_uploads"}}

# Preserve existing Django staff sessions and keep learner authentication opt-in.
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "school_portal.learner_auth.SchoolLearnerBackend",
]
SCHOOLS_SETUP_LINKS_ENABLED = env_bool("SCHOOLS_SETUP_LINKS_ENABLED", False)
SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED = env_bool("SCHOOLS_SETUP_ADMIN_ALERTS_ENABLED", False)
SCHOOLS_LEARNER_PAYMENT_GATE = env_bool("SCHOOLS_LEARNER_PAYMENT_GATE", True)
SCHOOLS_SETUP_LINK_HOURS = max(1, min(72, int(os.getenv("SCHOOLS_SETUP_LINK_HOURS", "24"))))


# Report and notification jobs are opt-in. No real-data report leaves South Africa.
SCHOOLS_REPORTS_ENABLED = env_bool("SCHOOLS_REPORTS_ENABLED", False)
SCHOOLS_REPORTS_EMAIL_ENABLED = env_bool("SCHOOLS_REPORTS_EMAIL_ENABLED", False)
SCHOOLS_REPORTS_ATTACH_SYNTHETIC_TUTOR_CSV = env_bool("SCHOOLS_REPORTS_ATTACH_SYNTHETIC_TUTOR_CSV", False)
SCHOOLS_REPORTS_SYNTHETIC_ONLY = env_bool("SCHOOLS_REPORTS_SYNTHETIC_ONLY", True)
SCHOOLS_REPORTS_RESIDENCY_VERIFIED = env_bool("SCHOOLS_REPORTS_RESIDENCY_VERIFIED", False)
SCHOOLS_REPORTS_ALLOW_TEST_STORAGE = False
SCHOOLS_REPORTS_REGION = os.getenv("SCHOOLS_REPORTS_REGION", "")
SCHOOLS_REPORTS_ADMIN_ORIGIN = os.getenv("SCHOOLS_REPORTS_ADMIN_ORIGIN", SCHOOLS_PORTAL_ORIGIN)
SCHOOLS_REPORTS_RECIPIENTS = env_list("SCHOOLS_REPORTS_RECIPIENTS")
SCHOOLS_REPORTS_MAX_ROWS = int(os.getenv("SCHOOLS_REPORTS_MAX_ROWS", "100000"))
SCHOOLS_REPORTS_MAX_FILE_BYTES = int(os.getenv("SCHOOLS_REPORTS_MAX_FILE_BYTES", str(100 * 1024 * 1024)))
SCHOOLS_REPORTS_SCHEDULER_ENABLED = env_bool("SCHOOLS_REPORTS_SCHEDULER_ENABLED", False)

_reports_bucket = os.getenv("SCHOOLS_REPORTS_BUCKET", "")
_reports_key = os.getenv("SCHOOLS_REPORTS_KMS_KEY", "")
if _reports_bucket and _reports_key and SCHOOLS_REPORTS_REGION in ("af-south-1", "eu-north-1"):
    STORAGES["school_reports"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": _reports_bucket,
            "region_name": SCHOOLS_REPORTS_REGION,
            "endpoint_url": f"https://s3.{SCHOOLS_REPORTS_REGION}.amazonaws.com",
            "addressing_style": "virtual",
            "signature_version": "s3v4",
            "default_acl": None,
            "location": "",
            "custom_domain": None,
            "cloudfront_signer": None,
            "access_key": None,
            "secret_key": None,
            "security_token": None,
            "session_profile": None,
            "file_overwrite": True,
            "querystring_auth": True,
            "querystring_expire": 300,
            "object_parameters": {
                "ServerSideEncryption": "aws:kms",
                "SSEKMSKeyId": _reports_key,
                "CacheControl": "private, no-store",
            },
        },
    }


if SCHOOLS_REPORTS_ENABLED and SCHOOLS_REPORTS_SCHEDULER_ENABLED:
    from celery.schedules import crontab

    CELERY_BEAT_SCHEDULE["weekly-school-activity-friday"] = {
        "task": "school_portal.generate_weekly_activity_report",
        "schedule": crontab(hour=7, minute=0, day_of_week="fri"),
        "options": {"queue": "school_reports"},
    }
