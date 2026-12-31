import logging
import time

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections

from household.integrations import deliver_webhooks
from household.observability import capture_error, log_event, touch_worker_heartbeat
from household.telegram_worker import progress, telegram_cycle
from household.workflows import run_due


def purge_households():
    from household.lifecycle import purge_deleted_households

    return purge_deleted_households(limit=20)


def purge_assistant():
    """Receipts are kept for a month. Unsent requests, unused proposals and codes go sooner."""
    from household.cloud import purge_requests

    return purge_requests()


def purge_files():
    from household.attachments import purge_files

    return purge_files()


class WorkerSchedule:
    """Elapsed-time deadlines survive variable polling, model and speech work."""

    def __init__(self):
        self.deadlines = {}

    def due(self, name, interval, *, force=False):
        now = time.monotonic()
        if not force and now < self.deadlines.get(name, 0):
            return False
        self.deadlines[name] = now + interval
        return True


def worker_cycle(cycles=0, once=False, schedule=None):
    close_old_connections()
    reminders, webhooks, telegram, purged, failed = 0, 0, 0, 0, False
    schedule = schedule or WorkerSchedule()
    tasks = [
        ("reminders", run_due, 60),
        ("webhooks", lambda: deliver_webhooks(limit=2), 0),
        ("telegram", telegram_cycle, 0),
        ("purged", purge_households, 3600),
    ]
    for kind, task, interval in tasks:
        if interval and not schedule.due(kind, interval, force=once):
            continue
        try:
            value = task()
            if kind == "reminders":
                reminders = value
            elif kind == "webhooks":
                webhooks = value
            elif kind == "telegram":
                telegram, telegram_failed = value
                failed |= telegram_failed
            else:
                purged = value
            progress()
        except Exception as exc:
            failed = True
            capture_error(exc, source="worker")
    if schedule.due("assistant", 3600, force=once):
        try:
            purge_assistant()
        except Exception as exc:
            failed = True
            capture_error(exc, source="worker")
    if schedule.due("files", 3600, force=once):
        try:
            purge_files()
        except Exception as exc:
            failed = True
            capture_error(exc, source="worker")
    if schedule.due("sessions", 86400, force=once):
        try:
            call_command("clearsessions", verbosity=0)
        except Exception as exc:
            failed = True
            capture_error(exc, source="worker")
    try:
        touch_worker_heartbeat(
            reminders=reminders,
            webhooks=webhooks,
            telegram=telegram,
            failed=failed,
            snapshot=schedule.due("snapshot", 60, force=once),
        )
    except Exception as exc:
        capture_error(exc, source="worker")
        # No false heartbeat when database health or operational collection failed.
        failed = True
    finally:
        close_old_connections()
    if reminders or webhooks or telegram or purged:
        log_event("worker_cycle_completed", source="worker", status=500 if failed else 200)
    elif failed:
        log_event("worker_cycle_failed", source="worker", level=logging.ERROR)
    return not failed


class Command(BaseCommand):
    help = "Deliver household work and record a durable health heartbeat."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        cycles = 0
        schedule = WorkerSchedule()
        while True:
            succeeded = worker_cycle(cycles, options["once"], schedule=schedule)
            cycles += 1
            if options["once"]:
                if not succeeded:
                    raise CommandError("Worker cycle failed; inspect structured diagnostics")
                break
            time.sleep(10)
