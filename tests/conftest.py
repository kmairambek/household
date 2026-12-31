import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-secret-0123456789abcdefghijklmnopqrstuvwxyz0123456789")
os.environ.setdefault("DJANGO_DEBUG", "true")
os.environ.setdefault("HOUSEHOLD_TESTING", "1")

import pytest  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

from household.models import Household, Member  # noqa: E402


@pytest.fixture
def owner(db):
    user = get_user_model().objects.create_user(
        "owner", password="Household-test-password-42", first_name="Alex"
    )
    return Member.objects.create(
        user=user, household=Household.objects.create(name="Test home"), role="owner"
    )


@pytest.fixture
def another_home(db):
    user = get_user_model().objects.create_user("other", password="Household-test-password-43")
    return Member.objects.create(
        user=user, household=Household.objects.create(name="Other home"), role="owner"
    )
