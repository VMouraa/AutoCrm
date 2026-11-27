import os
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'dev-only-change-before-production')
DEBUG = os.environ.get('DJANGO_DEBUG', '1') == '1'
ALLOWED_HOSTS = ['127.0.0.1', 'localhost']
# Vite changes the upstream Host but preserves the browser's Origin.
# Trust only the local development origins; production supplies its own list.
CSRF_TRUSTED_ORIGINS = [
    origin.strip() for origin in os.environ.get(
        'DJANGO_CSRF_TRUSTED_ORIGINS',
        'http://127.0.0.1:5173,http://localhost:5173' if DEBUG else '',
    ).split(',') if origin.strip()
]
INSTALLED_APPS = ['django.contrib.admin','django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions','django.contrib.messages','django.contrib.staticfiles','rest_framework','crm']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware','django.contrib.sessions.middleware.SessionMiddleware','django.middleware.common.CommonMiddleware','django.middleware.csrf.CsrfViewMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware','crm.inventory.image_uploads.VehicleImageUploadMiddleware','django.contrib.messages.middleware.MessageMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
TEMPLATES = [{'BACKEND':'django.template.backends.django.DjangoTemplates','DIRS':[],'APP_DIRS':True,'OPTIONS':{'context_processors':['django.template.context_processors.debug','django.template.context_processors.request','django.contrib.auth.context_processors.auth','django.contrib.messages.context_processors.messages']}}]
WSGI_APPLICATION = 'config.wsgi.application'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3',
                         'NAME': Path(os.environ.get('DJANGO_DATABASE_PATH', BASE_DIR / 'db.sqlite3')),
                         'OPTIONS': {'timeout': 10}}}
AUTH_PASSWORD_VALIDATORS = []
LANGUAGE_CODE = 'pt-br'
TIME_ZONE = 'America/Campo_Grande'
USE_TZ = True
STATIC_URL = 'static/'
# This directory is never published through MEDIA_URL or a development URL route.
VEHICLE_IMAGE_ROOT = Path(os.environ.get('VEHICLE_IMAGE_ROOT', BASE_DIR / 'media' / 'private' / 'vehicle_images'))
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    'vehicle_images': {
        'BACKEND': 'crm.inventory.image_storage.PrivateFileSystemStorage',
        'OPTIONS': {'location': VEHICLE_IMAGE_ROOT},
    },
}
# Policy for future ingress/processing services; these are not upload controls yet.
VEHICLE_IMAGE_POLICY = {
    'max_images_per_vehicle': int(os.environ.get('VEHICLE_IMAGE_MAX_COUNT', '30')),
    'max_upload_bytes': int(os.environ.get('VEHICLE_IMAGE_MAX_UPLOAD_BYTES', str(20 * 1024**2))),
    'max_pixels': int(os.environ.get('VEHICLE_IMAGE_MAX_PIXELS', '50000000')),
    'max_input_side': int(os.environ.get('VEHICLE_IMAGE_MAX_INPUT_SIDE', '8192')),
    'input_formats': ('JPEG', 'PNG', 'WEBP'),
    'max_webp_frames': 1,
    'output_format': 'JPEG',
    'max_output_side': int(os.environ.get('VEHICLE_IMAGE_MAX_OUTPUT_SIDE', '2560')),
    'jpeg_quality': int(os.environ.get('VEHICLE_IMAGE_JPEG_QUALITY', '85')),
    'max_thumbnail_side': int(os.environ.get('VEHICLE_IMAGE_MAX_THUMBNAIL_SIDE', '480')),
    'store_quota_bytes': int(os.environ.get('VEHICLE_IMAGE_STORE_QUOTA_BYTES', str(5 * 1024**3))),
}
VEHICLE_IMAGE_RUNTIME = {
    'process_timeout_seconds': 20,
    'process_memory_bytes': 1024 * 1024**2,
    'max_concurrent_processing': 2,
    'database_retry_attempts': 8,
    'uploads_per_user_minute': 30,
    'uploads_per_store_minute': 60,
    'upload_lease_seconds': 180,
    'idempotency_hours': 24,
    'orphan_grace_hours': 24,
    'cleanup_inline': True,
}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
REST_FRAMEWORK = {'DEFAULT_PERMISSION_CLASSES':['rest_framework.permissions.IsAuthenticated'],'DEFAULT_AUTHENTICATION_CLASSES':['rest_framework.authentication.SessionAuthentication'],'DEFAULT_PAGINATION_CLASS':'rest_framework.pagination.PageNumberPagination','PAGE_SIZE':20}
