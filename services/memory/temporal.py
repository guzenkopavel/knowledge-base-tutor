"""Interpret fact time without turning plans or uncertain dates into events."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _interval(when):
    precision = when['precision']
    if precision == 'instant':
        return _instant(when['at']), None
    if precision in ('range', 'approximate'):
        return _instant(when['from']), _instant(when['before'])
    if precision == 'day' and when.get('zone'):
        zone = ZoneInfo(when['zone'])
        day = date.fromisoformat(when['date'])
        start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
        end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
        return (start, end) if start < end else None
    return None


def temporal_match(fact, view):
    """At/between are half-open; unresolved subject time never matches."""
    mode = view['mode']
    if mode not in ('at', 'between'):
        return True
    lower = view['valid_at'] if mode == 'at' else view['from']
    upper = None if mode == 'at' else view['before']
    effective = _instant(fact['effective_at']) if fact.get('effective_at') else None
    until = _instant(fact['effective_until']) if fact.get('effective_until') else None
    if mode == 'at':
        if effective and lower < effective or until and lower >= until:
            return False
    else:
        if effective:
            lower = max(lower,effective)
        if until:
            upper = min(upper,until)
        if lower >= upper:
            return False
    when = fact.get('when')
    if not when:
        # Only an explicitly timed rule provides an interval for between.
        return mode == 'at' or bool(effective or until)
    if when['precision'] == 'weekly':
        if not when.get('zone'):
            return False
        try:
            zone = ZoneInfo(when['zone'])
            weekday = ('MO','TU','WE','TH','FR','SA','SU').index(when['weekday'])
            if mode == 'at':
                return lower.astimezone(zone).weekday() == weekday
            first, last = lower.astimezone(zone).date(), (upper - timedelta(microseconds=1)).astimezone(zone).date()
            candidate = first + timedelta(days=(weekday-first.weekday()) % 7)
            while candidate <= last:
                # Some zone changes skip a whole local date (for example,
                # Apia on 2011-12-30). Its two local midnights denote the
                # same instant, so no occurrence exists on that weekday.
                start = datetime.combine(candidate, time.min, zone).astimezone(timezone.utc)
                end = datetime.combine(candidate + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
                if start < end and start < upper and end > lower:
                    return True
                candidate += timedelta(days=7)
            return False
        except (ZoneInfoNotFoundError, ValueError, OverflowError):
            return False
    try:
        interval = _interval(when)
    except (ZoneInfoNotFoundError, ValueError, OverflowError):
        return False
    if interval is None:
        return False
    start, end = interval
    if mode == 'at':
        return start == lower if end is None else start <= lower < end
    return lower <= start < upper if end is None else start < upper and end > lower


def time_reading(fact, as_of):
    result = {key:fact[key] for key in ('when','effective_at','effective_until','review_after','until_event') if key in fact}
    when = fact.get('when')
    invalid_day = False
    if when and when.get('precision') == 'day' and when.get('zone'):
        try:
            invalid_day = _interval(when) is None
        except (ZoneInfoNotFoundError, ValueError, OverflowError):
            invalid_day = True
    if fact.get('until_event') or when and (when['precision'] in ('unknown','after_event')
                                            or when['precision'] in ('day','weekly') and not when.get('zone')
                                            or invalid_day):
        status = 'unresolved'
    elif (fact['kind'] == 'stated_preference' and fact.get('effective_at')
          and as_of < _instant(fact['effective_at'])):
        status = 'planned'
    elif (fact['kind'] == 'stated_preference' and fact.get('effective_until')
          and _instant(fact['effective_until']) <= as_of):
        # A reminder to review cannot extend a rule's validity interval.
        status = 'expired'
    elif fact.get('outcome') in ('cancelled', 'moved', 'occurred', 'unknown'):
        # An explicit outcome is stronger than a reminder to review it.
        status = {'unknown':'outcome_unknown'}.get(fact['outcome'],fact['outcome'])
    elif fact.get('review_after') and _instant(fact['review_after']) <= as_of:
        status = 'needs_check'
    elif fact.get('outcome') in (None, 'planned') and fact['kind'] in ('reported_plan','reminder_request') and _past_when(when, as_of):
        status = 'outcome_unknown'
    elif fact.get('outcome'):
        status = {'unknown':'outcome_unknown'}.get(fact['outcome'],fact['outcome'])
    elif fact['kind'] in ('reported_plan','reminder_request'):
        status = 'planned'
    elif fact.get('effective_until') and _instant(fact['effective_until']) <= as_of:
        status = 'expired'
    else:
        status = 'active'
    result['status'] = status
    return result


def _past_when(when, as_of):
    if not when:
        return False
    try:
        interval = _interval(when)
    except (ZoneInfoNotFoundError, ValueError, OverflowError):
        return False
    if interval is None:
        return False
    start, end = interval
    return as_of >= end if end is not None else as_of > start
