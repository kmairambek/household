"""A complete space for tests: the shipped garage template rendered with its samples."""

from datetime import date

from household.template_build import render
from household.template_catalog import template_files
from household_sdk.contracts import ChangeRequest

# The same space through HTTP: POST /api/templates/apply
SAMPLE = {"keys": ["garage"], "expected_version": 0, "with_samples": True}


def sample_space(version, key, today=None):
    return ChangeRequest.model_validate(
        {
            "expected_version": version,
            "idempotency_key": key,
            "summary": "Created a sample space",
            "operations": render(template_files()["garage"], "en", today or date.today(), True),
        }
    )
