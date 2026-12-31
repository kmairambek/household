import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-0123456789abcdefghijklmnopqrstuvwxyz0123456789")
os.environ.setdefault("DJANGO_DEBUG", "true")
os.environ.setdefault("HOUSEHOLD_TESTING", "1")
from .settings import *  # noqa: E402,F403

ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
