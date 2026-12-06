"""Time-only checks for explicit one-off reminders.

These helpers neither authorize a reminder nor decide whether it may be sent.
The caller supplies the current server time and the product's quiet-hours zone.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class AmbiguousReminderTime(ValueError):
    pass


@dataclass(frozen=True)
class ReminderTime:
    due_at: datetime
    deliver_before: datetime
    zone: str


def _instant(value):
    if isinstance(value,str):
        try:
            value=datetime.fromisoformat(value.replace('Z','+00:00'))
        except ValueError:
            raise AmbiguousReminderTime() from None
    if not isinstance(value,datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise AmbiguousReminderTime()
    return value


def reminder_time(fact):
    """Parse an explicitly offset instant and a separate IANA timezone."""
    if not isinstance(fact,dict) or fact.get('kind')!='reminder_request':
        raise AmbiguousReminderTime()
    when=fact.get('when')
    if not isinstance(when,dict) or when.get('precision')!='instant':
        raise AmbiguousReminderTime()
    zone=when.get('zone')
    if not isinstance(zone,str) or not zone or len(zone)>128:
        raise AmbiguousReminderTime()
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError,ValueError):
        raise AmbiguousReminderTime() from None
    due=_instant(when.get('at'))
    before=_instant(fact.get('deliver_before'))
    # The offset makes this an absolute instant. The separate IANA zone may
    # legitimately differ from the timestamp's representation (e.g. UTC).
    if before<=due:
        raise AmbiguousReminderTime()
    return ReminderTime(due.astimezone(timezone.utc),before.astimezone(timezone.utc),zone)


def is_due(window, now):
    now=_instant(now).astimezone(timezone.utc)
    return window.due_at<=now<window.deliver_before


def in_quiet_hours(now, zone, start, end):
    """Use [start,end) wall-clock time in the specified IANA timezone."""
    if (not isinstance(zone,str) or not zone or not isinstance(start,time) or not isinstance(end,time)
            or start.tzinfo is not None or end.tzinfo is not None or start==end):
        raise ValueError('invalid quiet hours')
    try:
        local=_instant(now).astimezone(ZoneInfo(zone)).time()
    except (ZoneInfoNotFoundError,ValueError,TypeError):
        raise ValueError('invalid quiet hours') from None
    return start<=local<end if start<end else local>=start or local<end


def send_deadline(window, now, lease_until, zone, start, end):
    """Bound an authorized handoff by its window, lease and next quiet boundary.

    This function does not authorize a handoff. It deliberately expires before
    a timezone offset transition so the caller must recheck after a DST jump.
    """
    now = _instant(now).astimezone(timezone.utc)
    lease_until = _instant(lease_until).astimezone(timezone.utc)
    if not is_due(window, now) or lease_until <= now or in_quiet_hours(now, zone, start, end):
        raise ValueError('handoff is not currently allowed')
    from services.memory.context import _boundaries
    deadline = min(window.deliver_before, lease_until, _boundaries(now, zone, [], []))
    local_zone = ZoneInfo(zone)
    local_date = now.astimezone(local_zone).date()
    # Before the first offset transition local wall time is monotonic. Check
    # both folds and reject imaginary wall times through an exact round trip.
    for day in (local_date, local_date + timedelta(days=1)):
        wall = datetime.combine(day, start)
        for fold in (0, 1):
            candidate = wall.replace(tzinfo=local_zone, fold=fold).astimezone(timezone.utc)
            if (now < candidate < deadline and candidate.astimezone(local_zone).replace(tzinfo=None) == wall
                    and in_quiet_hours(candidate, zone, start, end)):
                deadline = candidate
    return deadline
