"""Household-local reminder schedules with bounded, cached permission checks."""

from calendar import isleap
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q, TextField
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast, Substr
from django.utils import timezone

from .kernel import (
    KernelError,
    field_visible,
    readable,
    resources,
    scope_allows,
    serialize,
    transaction_actor,
)
from .models import Member, Notification


def local_today(household):
    return timezone.now().astimezone(ZoneInfo(household.timezone)).date()


def record_visible(actor, record, typ):
    # Type is fetched once per household pass, never once per row/recipient.
    return bool(
        typ
        and not record.archived
        and readable(actor, typ)
        and scope_allows(record.body["visibility"], actor, record.owner_id)
    )


def occurrence_for(body, record, today):
    if body.get("schedule", "date") == "weekly":
        return today if today.weekday() in body.get("weekdays", []) else None
    value = record.body["data"].get(body["date_field"])
    if not value:
        return None
    value = date.fromisoformat(value)
    if body.get("schedule") == "yearly":
        occurrence = yearly_date(value, today.year)
        return occurrence if occurrence >= today else yearly_date(value, today.year + 1)
    return value + timedelta(days=body.get("offset_days", 0))


def yearly_date(value, year):
    # Match the agenda renderer: leap-day anniversaries fall on February 28
    # in a non-leap year, without changing the underlying birthday.
    day = 28 if value.month == 2 and value.day == 29 and not isleap(year) else value.day
    return date(year, value.month, day)


def scheduled_records(actor, body, today):
    records = resources(actor).filter(kind="record", archived=False, body__type_key=body["type_key"])
    if body.get("schedule", "date") == "weekly":
        return records.order_by("id")[:2000] if today.weekday() in body["weekdays"] else []
    if body.get("schedule") == "yearly":
        end = today + timedelta(days=body["days_before"])
        start_md, end_md = today.strftime("%m-%d"), end.strftime("%m-%d")
        selected = Q(anniversary__gte=start_md, anniversary__lte=end_md)
        if end.year > today.year:
            selected = Q(anniversary__gte=start_md) | Q(anniversary__lte=end_md)
        for year in range(today.year, end.year + 1):
            if not isleap(year) and today <= date(year, 2, 28) <= end:
                selected |= Q(anniversary="02-29")
        candidates = (
            records.annotate(
                anniversary=Substr(
                    Cast(KeyTextTransform(body["date_field"], KeyTransform("data", "body")), TextField()),
                    6,
                    5,
                )
            )
            .filter(selected)
            .order_by("id")[:2000]
        )
        return [row for row in candidates if today <= occurrence_for(body, row, today) <= end]
    offset = timedelta(days=body.get("offset_days", 0))
    start = today - offset
    end = start + timedelta(days=body["days_before"])
    # Canonical YYYY-MM-DD fields sort as dates. KeyTransform preserves literal
    # user field keys, including double underscores, on PostgreSQL and SQLite.
    return (
        records.annotate(
            reminder_date=Cast(
                KeyTextTransform(body["date_field"], KeyTransform("data", "body")), TextField()
            )
        )
        .filter(reminder_date__gte=start.isoformat(), reminder_date__lte=end.isoformat())
        .order_by("id")[:2000]
    )


@transaction.atomic
def run_for_household(actor, today=None, only_owner=None):
    home, actor = transaction_actor(actor)
    if actor.role not in ("owner", "adult"):
        return 0
    today = today or local_today(home)
    members = {
        member.id: member
        for member in Member.objects.filter(
            household_id=home.id, user__is_active=True, is_active=True
        ).order_by("id")[:50]
    }
    types = {typ.key: typ for typ in resources(actor).filter(kind="type", archived=False)}
    workflows = resources(actor).filter(kind="workflow", archived=False, body__enabled=True)
    if only_owner is not None:
        workflows = workflows.filter(owner_id=only_owner)
    delivered = 0
    for workflow in workflows:
        author = members.get(workflow.owner_id)
        body, typ = workflow.body, types.get(workflow.body["type_key"])
        if not author or author.role not in ("owner", "adult") or not typ or not readable(author, typ):
            continue
        field = next((field for field in typ.body["fields"] if field["key"] == body.get("date_field")), None)
        if body.get("schedule", "date") != "weekly" and field is None:
            continue
        recipients = [
            member
            for member in members.values()
            if body["recipients"] == "household"
            or body["recipients"] == "self"
            and member.id == author.id
            or body["recipients"] == "adults"
            and member.role in ("owner", "adult")
        ]
        for record in scheduled_records(actor, body, today):
            if (
                not record_visible(author, record, typ)
                or field
                and not field_visible(author, field, record.owner_id)
            ):
                continue
            occurrence = occurrence_for(body, record, today)
            if occurrence is None:
                continue
            for recipient in recipients:
                if (
                    not record_visible(recipient, record, typ)
                    or field
                    and not field_visible(recipient, field, record.owner_id)
                ):
                    continue
                _, created = Notification.objects.get_or_create(
                    household_id=home.id,
                    recipient=recipient,
                    workflow_key=workflow.key,
                    record_key=record.key,
                    occurrence=occurrence.isoformat(),
                )
                delivered += created
    return delivered


def run_for_member(actor, today=None):
    # Retain the public per-author helper; the worker uses one shared household pass.
    return run_for_household(actor, today, only_owner=actor.id)


def run_due():
    delivered, seen = 0, set()
    for actor in (
        Member.objects.filter(
            user__is_active=True,
            is_active=True,
            household__deleted_at__isnull=True,
            role__in=["owner", "adult"],
        )
        .order_by("household_id", "id")
        .iterator()
    ):
        if actor.household_id not in seen:
            seen.add(actor.household_id)
            try:
                delivered += run_for_household(actor)
            except KernelError as error:
                if error.code not in {"household_deleted", "not_found", "unauthorized"}:
                    raise
    return delivered


def notifications(actor):
    items = list(
        Notification.objects.filter(household_id=actor.household_id, recipient=actor).order_by("-created_at")[
            :100
        ]
    )
    if not items:
        return []
    records = {
        r.key: r
        for r in resources(actor).filter(
            kind="record", archived=False, key__in={item.record_key for item in items}
        )
    }
    workflows = {
        w.key: w
        for w in resources(actor).filter(
            kind="workflow", archived=False, body__enabled=True, key__in={item.workflow_key for item in items}
        )
    }
    types = {
        t.key: t
        for t in resources(actor).filter(
            kind="type", archived=False, key__in={r.body["type_key"] for r in records.values()}
        )
    }
    authors = {
        member.id: member
        for member in Member.objects.filter(
            household_id=actor.household_id,
            is_active=True,
            user__is_active=True,
            role__in=["owner", "adult"],
            id__in={w.owner_id for w in workflows.values()},
        )
    }
    pages = {}
    for page in resources(actor).filter(kind="page", archived=False):
        if readable(actor, page):
            for component in page.body.get("components", []):
                if type_key := component.get("type_key"):
                    pages.setdefault(type_key, page.key)
    output = []
    for item in items:
        record, workflow = records.get(item.record_key), workflows.get(item.workflow_key)
        typ = types.get(record.body["type_key"]) if record else None
        author = authors.get(workflow.owner_id) if workflow else None
        if (
            not record
            or not workflow
            or not author
            or not record_visible(actor, record, typ)
            or not record_visible(author, record, typ)
        ):
            continue
        body = workflow.body
        if (
            body["type_key"] != record.body["type_key"]
            or body["recipients"] == "self"
            and actor.id != author.id
            or body["recipients"] == "adults"
            and actor.role not in ("owner", "adult")
        ):
            continue
        view = serialize(actor, record, record_type=typ)["body"]["data"]
        if body.get("schedule", "date") == "weekly":
            valid = date.fromisoformat(item.occurrence).weekday() in body["weekdays"]
        else:
            field = next((f for f in typ.body["fields"] if f["key"] == body.get("date_field")), None)
            valid = (
                field is not None
                and field["key"] in view
                and field_visible(author, field, record.owner_id)
                and occurrence_for(body, record, date.fromisoformat(item.occurrence))
                == date.fromisoformat(item.occurrence)
            )
        if not valid:
            continue
        output.append(
            {
                "id": item.id,
                "title": view.get(typ.body["title_field"], typ.body["label"]),
                "due": item.occurrence,
                "read": item.read,
                "created_at": item.created_at.isoformat(),
                "household_id": str(actor.household_id),
                "type_key": typ.key,
                "record_key": record.key,
                "page_key": pages.get(typ.key),
                "link": f"/h/{actor.household_id}/record/{record.key}",
            }
        )
    return output
