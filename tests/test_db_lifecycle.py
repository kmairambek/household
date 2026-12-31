"""PostgreSQL sessions do not accumulate after asynchronous ORM work."""

import asyncio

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
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = ANY(%s)", [pids])
        assert cursor.fetchone()[0] == 0
