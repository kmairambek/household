"""One connection lifecycle for every sync ORM segment dispatched from async code."""

from functools import wraps

from asgiref.sync import sync_to_async
from django.db import close_old_connections


async def run_db(function, *args, **kwargs):
    def run():
        close_old_connections()
        try:
            return function(*args, **kwargs)
        finally:
            close_old_connections()

    return await sync_to_async(run, thread_sensitive=False)()


def db_endpoint(function):
    @wraps(function)
    async def wrapped(*args, **kwargs):
        return await run_db(function, *args, **kwargs)

    return wrapped
