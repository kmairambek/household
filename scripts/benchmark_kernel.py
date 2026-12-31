"""Measure validation and transactional writes; all benchmark data rolls back."""

import json
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.testing")
import django  # noqa: E402

django.setup()
from django.contrib.auth import get_user_model  # noqa: E402
from django.db import connection, transaction  # noqa: E402

from household.kernel import execute  # noqa: E402
from household.models import Household, Member  # noqa: E402
from household_sdk.contracts import ChangeRequest  # noqa: E402
from tests.sample_space import sample_space  # noqa: E402

sample = sample_space(0, "benchmark-example").model_dump_json()
timings = []
for _ in range(2000):
    start = time.perf_counter_ns()
    ChangeRequest.model_validate_json(sample)
    timings.append((time.perf_counter_ns() - start) / 1e6)

with transaction.atomic():
    user = get_user_model().objects.create_user("benchmark_" + uuid.uuid4().hex)
    actor = Member.objects.create(
        user=user, household=Household.objects.create(name="Benchmark"), role="owner"
    )
    execute(actor, sample_space(0, "benchmark-example"))
    writes = []
    for i in range(100):
        req = ChangeRequest.model_validate(
            {
                "expected_version": i + 1,
                "idempotency_key": f"benchmark-write-{i}",
                "summary": "Benchmark insert",
                "operations": [
                    {
                        "op": "records.create",
                        "key": f"bench_{i}",
                        "type_key": "vehicle",
                        "data": {"name": f"Vehicle {i}"},
                    }
                ],
            }
        )
        start = time.perf_counter_ns()
        execute(actor, req)
        writes.append((time.perf_counter_ns() - start) / 1e6)
    transaction.set_rollback(True)


def stats(values):
    return {
        "iterations": len(values),
        "median_ms": round(statistics.median(values), 3),
        "p95_ms": round(sorted(values)[int(len(values) * 0.95) - 1], 3),
    }


print(
    json.dumps(
        {
            "database": connection.vendor,
            "ten_operation_validation": stats(timings),
            "one_record_transaction": stats(writes),
            "caveat": "Local sequential benchmark under an outer rollback transaction. Includes DB round trips, excludes durable outer COMMIT, network HTTP, model time, and contention.",
        },
        indent=2,
    )
)
