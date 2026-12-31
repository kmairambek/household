"""PostgreSQL sessions do not accumulate after asynchronous ORM work."""

import asyncio
import time

import pytest
from django.db import connection

from household.db import run_db


@pytest.mark.django_db(transaction=True)
def test_parallel_async_segments_release_their_postgres_connections():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL connection lifecycle proof")

    def database_segment():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            return cursor.fetchone()[0]

    async def exercise():
        return await asyncio.gather(*(run_db(database_segment) for _ in range(40)))

    pids = asyncio.run(exercise())
    # The server ends a closed connection a moment later. A leaked one never goes away.
    deadline = time.monotonic() + 5
    while True:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = ANY(%s)", [pids])
            left = cursor.fetchone()[0]
        if not left or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert left == 0
