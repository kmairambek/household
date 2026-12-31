"""When a repeating reminder is due. Only dates and clocks: nothing here reads or saves anything.

Days, weeks, months and years follow the household's calendar and clock, so eight in the morning stays
eight in the morning when the clocks change. Hours are real hours.
"""

from calendar import monthrange
from datetime import date, datetime, time, timedelta


def start_of(value, every, zone):
    """Where counting begins, on the household's clock, and whether the time of day matters."""
    if len(value) == 10:
        start, timed = datetime.combine(date.fromisoformat(value), time()), False
    else:
        start, timed = datetime.fromisoformat(value).astimezone(zone).replace(tzinfo=None), True
    if every["time"]:
        start, timed = datetime.combine(start.date(), time.fromisoformat(every["time"])), True
    return start, timed


def later(start, every, turns):
    size = every["count"] * turns
    if every["unit"] in ("day", "week"):
        return start + timedelta(days=size * (7 if every["unit"] == "week" else 1))
    months = start.month - 1 + size * (12 if every["unit"] == "year" else 1)
    year, month = start.year + months // 12, months % 12 + 1
    return start.replace(year=year, month=month, day=min(start.day, monthrange(year, month)[1]))


def turns_until(start, every, moment):
    """How many whole turns fit between the start and this moment. Negative before the start."""
    if every["unit"] in ("day", "week"):
        return (moment - start) // (later(start, every, 1) - start)
    size = every["count"] * (12 if every["unit"] == "year" else 1)
    turns = ((moment.year - start.year) * 12 + moment.month - start.month) // size
    return turns - 1 if later(start, every, turns) > moment else turns


def text_of(moment, timed, zone):
    return moment.replace(tzinfo=zone).isoformat(timespec="minutes") if timed else moment.date().isoformat()


def moment_of(occurrence, zone):
    """An occurrence as a moment. One without a time lasts the whole day, so its end counts."""
    if len(occurrence) == 10:
        return datetime.combine(date.fromisoformat(occurrence), time.max, zone)
    return datetime.fromisoformat(occurrence)


def turn(value, every, zone, now, *, skip=0, end=None):
    """The latest turn that is due at `now`, or with `skip` one that comes later. None before the first."""
    first = 0 if every["date_means"] == "next" else 1
    if end:
        now = min(now, moment_of(end, zone))
    try:
        if every["unit"] == "hour":
            start = datetime.fromisoformat(value)
            step = timedelta(hours=every["count"])
            turns = max((now - start) // step, first - 1) + skip
            moment = (start + step * turns).astimezone(zone).replace(tzinfo=None)
            timed = True
        else:
            start, timed = start_of(value, every, zone)
            turns = (
                max(turns_until(start, every, now.astimezone(zone).replace(tzinfo=None)), first - 1) + skip
            )
            moment = later(start, every, turns) if turns >= first else start
    except (OverflowError, ValueError):
        return None
    if turns < first or end and moment.date() > date.fromisoformat(end):
        return None
    return text_of(moment, timed, zone)
