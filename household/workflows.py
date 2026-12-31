"""Household-local reminder schedules with bounded, cached permission checks."""

from calendar import isleap
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q, TextField
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast, Substr
from django.utils import timezone

from household_sdk.contracts import ChangeRequest

from .kernel import (
    KernelError,
    execute,
    fail,
    field_visible,
    readable,
    resources,
    scope_allows,
    serialize,
    transaction_actor,
)
from .models import Household, Member, Notification
from .repeats import moment_of, turn

# One rule makes at most this many reminders in a day, so an imported file cannot flood a family.
MOST_DUE = 2000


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


def can_see(member, record, typ, field):
    return record_visible(member, record, typ) and (
        field is None or field_visible(member, field, record.owner_id)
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


def repeats(body):
    """How a reminder comes back, for the ones that do."""
    return body["every"] if body.get("schedule") == "every" else None


def turn_for(body, record, zone, now, **options):
    every, data = repeats(body), record.body["data"]
    value = data.get(body["date_field"])
    end = data.get(every["until_field"]) if every["until_field"] else None
    return turn(value, every, zone, now, end=end, **options) if value else None


def still_due(body, record, occurrence, home):
    """The entry and the rule still lead to this reminder, whatever was changed since it was made."""
    zone = ZoneInfo(home.timezone)
    if repeats(body):
        return turn_for(body, record, zone, moment_of(occurrence, zone)) == occurrence
    if len(occurrence) != 10:
        return False
    day = date.fromisoformat(occurrence)
    return occurrence_for(body, record, day) == day


def yearly_date(value, year):
    # Match the agenda renderer: leap-day anniversaries fall on February 28
    # in a non-leap year, without changing the underlying birthday.
    day = 28 if value.month == 2 and value.day == 29 and not isleap(year) else value.day
    return date(year, value.month, day)


def scheduled_records(actor, body, today):
    records = resources(actor).filter(kind="record", archived=False, body__type_key=body["type_key"])
    if body.get("schedule", "date") == "weekly":
        return records.order_by("-id")[:MOST_DUE] if today.weekday() in body["weekdays"] else []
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
            .order_by("-id")[:MOST_DUE]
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
        .order_by("-id")[:MOST_DUE]
    )


def repeating_records(actor, body, zone, now):
    """Entries whose reminder has come round, the newest date first, each with its turn."""
    every = repeats(body)
    now += timedelta(days=body["days_before"])
    # A first, rough choice by day. A day more on both sides covers other time zones.
    latest = now.astimezone(zone).date() + timedelta(days=1)
    if every["date_means"] == "last":
        latest -= timedelta(
            days=every["count"] * {"day": 1, "week": 7, "month": 28, "year": 365}.get(every["unit"], 0)
        )
    records = (
        resources(actor)
        .filter(kind="record", archived=False, body__type_key=body["type_key"])
        .annotate(
            reminder_date=Cast(
                KeyTextTransform(body["date_field"], KeyTransform("data", "body")), TextField()
            )
        )
        .filter(reminder_date__gt="")
    )
    if every["entries"] == "newest":
        # All of them, due or not: an older entry must not speak up because the newest one is not due yet.
        return [(row, turn_for(body, row, zone, now)) for row in newest_first(records, body)]
    found = []
    yesterday = (now.astimezone(zone).date() - timedelta(days=1)).isoformat()
    waiting = records.filter(reminder_date__lt=(latest + timedelta(days=1)).isoformat()).order_by("-id")
    for row in waiting.iterator(chunk_size=500):
        if len(found) == MOST_DUE:
            break
        end = row.body["data"].get(every["until_field"]) if every["until_field"] else None
        # A new rule says nothing about what ended long ago.
        if not (end and end < yesterday) and (due := turn_for(body, row, zone, now)):
            found.append((row, due))
    return found


def newest_first(records, body):
    # Times are saved with their own offset, so the exact order needs the moment, not the text.
    rows = list(records.order_by("-reminder_date", "-id")[:200])
    return sorted(
        rows,
        key=lambda row: datetime.fromisoformat(row.body["data"][body["date_field"]]).timestamp(),
        reverse=True,
    )


@transaction.atomic
def run_for_household(actor, today=None, only_owner=None, now=None):
    home, actor = transaction_actor(actor)
    if actor.role not in ("owner", "adult"):
        return 0
    zone = ZoneInfo(home.timezone)
    now = now or (datetime.combine(today, time(12), zone) if today else timezone.now())
    today = today or now.astimezone(zone).date()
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
        every = repeats(body)
        if every:
            due = repeating_records(actor, body, zone, now)
        else:
            due = [
                (record, day.isoformat())
                for record in scheduled_records(actor, body, today)
                if (day := occurrence_for(body, record, today))
            ]
        due = [(record, occurrence) for record, occurrence in due if can_see(author, record, typ, field)]
        known = set(
            Notification.objects.filter(
                household_id=home.id, workflow_key=workflow.key, record_key__in=[row.key for row, _ in due]
            ).values_list("recipient_id", "record_key", "occurrence")
        )
        for recipient in recipients:
            for record, occurrence in due:
                if not can_see(recipient, record, typ, field):
                    continue
                if occurrence and (recipient.id, record.key, occurrence) not in known:
                    earlier = {"household_id": home.id, "recipient": recipient, "workflow_key": workflow.key}
                    if every:
                        # Someone who was away finds one reminder, not one for every turn they missed.
                        same = {} if every["entries"] == "newest" else {"record_key": record.key}
                        Notification.objects.filter(**earlier, **same, read=False).update(read=True)
                    _, created = Notification.objects.get_or_create(
                        **earlier, record_key=record.key, occurrence=occurrence
                    )
                    delivered += created
                if every and every["entries"] == "newest":
                    break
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


def is_newest(actor, author, body, record, typ, field):
    """In a diary only the last entry both people can see counts."""
    records = (
        resources(actor)
        .filter(kind="record", archived=False, body__type_key=body["type_key"])
        .annotate(
            reminder_date=Cast(
                KeyTextTransform(body["date_field"], KeyTransform("data", "body")), TextField()
            )
        )
        .filter(reminder_date__gt="")
    )
    seen = (
        row
        for row in newest_first(records, body)
        if can_see(actor, row, typ, field) and can_see(author, row, typ, field)
    )
    return next(seen, record).key == record.key


def reminder_for(actor, author, workflow, record, typ, occurrence):
    """What this person is told now, or None when the entry, the rule or somebody's access has changed."""
    body = workflow.body
    if (
        not record_visible(actor, record, typ)
        or not record_visible(author, record, typ)
        or author.role not in ("owner", "adult")
        or body["type_key"] != typ.key
        or body["recipients"] == "self"
        and actor.id != author.id
        or body["recipients"] == "adults"
        and actor.role not in ("owner", "adult")
    ):
        return None
    every, field = repeats(body), None
    if body.get("schedule", "date") != "weekly":
        field = next((f for f in typ.body["fields"] if f["key"] == body.get("date_field")), None)
        if field is None or not can_see(actor, record, typ, field) or not can_see(author, record, typ, field):
            return None
    diary = bool(every and every["entries"] == "newest")
    if not still_due(body, record, occurrence, actor.household) or (
        diary and not is_newest(actor, author, body, record, typ, field)
    ):
        return None
    view = serialize(actor, record, record_type=typ)["body"]["data"]
    owner_id = actor.id if diary else record.owner_id
    writes = actor.role != "viewer" and scope_allows(typ.body["policy"]["write"], actor, owner_id)
    return {
        "title": body["label"] if diary else view.get(typ.body["title_field"], typ.body["label"]),
        "label": body["label"],
        "due": occurrence,
        "action": ("add" if diary else "done") if every and writes else None,
        "field": field,
    }


def notifications(actor):
    items = list(
        Notification.objects.filter(household_id=actor.household_id, recipient=actor).order_by(
            "read", "-created_at"
        )[:100]
    )
    if not items:
        return []
    items.sort(key=lambda item: item.created_at, reverse=True)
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
    output, told = [], set()
    for item in items:
        record, workflow = records.get(item.record_key), workflows.get(item.workflow_key)
        typ = types.get(record.body["type_key"]) if record else None
        author = authors.get(workflow.owner_id) if workflow else None
        if not typ or not author or (workflow.key, record.key) in told:
            continue
        found = reminder_for(actor, author, workflow, record, typ, item.occurrence)
        if not found:
            continue
        if repeats(workflow.body):
            told.add((workflow.key, record.key))
        output.append(
            {
                "id": item.id,
                **{name: found[name] for name in ("title", "label", "due", "action")},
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


def finish(actor, notification_id, summary, source="member"):
    """Done: write the new date into the entry. That moves the next reminder on, and can be undone."""
    note = Notification.objects.filter(
        pk=notification_id, recipient=actor, household_id=actor.household_id
    ).first()
    if note is None:
        fail("not_found", "Notification not found", 404)
    actor.household = Household.objects.get(pk=actor.household_id)
    live = resources(actor).filter(archived=False)
    record = live.filter(kind="record", key=note.record_key).first()
    workflow = live.filter(kind="workflow", key=note.workflow_key, body__enabled=True).first()
    typ = live.filter(kind="type", key=record.body["type_key"]).first() if record else None
    author = (
        Member.objects.filter(pk=workflow.owner_id, is_active=True, user__is_active=True).first()
        if workflow
        else None
    )
    found = typ and author and reminder_for(actor, author, workflow, record, typ, note.occurrence)
    if not found:
        fail("reminder_moved", "This reminder was already done or changed", 409)
    if found["action"] != "done":
        fail("forbidden", "This reminder cannot be marked as done", 403)
    body, now, zone = workflow.body, timezone.now(), ZoneInfo(actor.household.timezone)
    every, data = repeats(body), record.body["data"]
    if every["date_means"] == "last":
        value = now.astimezone(zone).isoformat(timespec="minutes")
    else:
        # The turn after the one this reminder was about, or after today when some were missed.
        since = max(now, moment_of(note.occurrence, zone))
        value = turn(data[body["date_field"]], every, zone, since, skip=1)
        if value is None:
            fail("reminder_moved", "This reminder was already done or changed", 409)
    if found["field"]["kind"] == "date":
        value = value[:10]
    change = execute(
        actor,
        ChangeRequest.model_validate(
            {
                "expected_version": actor.household.version,
                # The same tap twice is one change. After an undo the entry has a new version.
                "idempotency_key": f"done:{note.pk}:{record.version}",
                "summary": summary,
                "operations": [
                    {"op": "records.update", "key": record.key, "data": {body["date_field"]: value}}
                ],
            }
        ),
        source,
    )
    end = data.get(every["until_field"]) if every["until_field"] else None
    # With a "next" date the entry itself says when; with a "last" date it is one turn later.
    skip = 1 if every["date_means"] == "last" else 0
    start = max(now, moment_of(value, zone)) if skip == 0 else now
    return {
        "change": change,
        "title": found["title"],
        "next": turn(value, every, zone, start, skip=skip, end=end),
    }
