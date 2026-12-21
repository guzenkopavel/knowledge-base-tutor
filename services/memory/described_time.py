"""Calendar of a *described* event, independent of the timestamp of its report."""
import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo


_MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
_DAY = re.compile(r'\b(\d{1,2} (?:' + '|'.join(_MONTHS) + r')(?: \d{4}(?: года)?)?|в \d{4} году|'
                  r'позавчера|вчера|сегодня|послезавтра|завтра|на прошлой неделе|неделю назад|в прошлом году|год назад|'
                  r'yesterday|today|last week|a week ago|last year|a year ago)\b', re.I)
_VISIT = re.compile(r'^(?:(?:недавно )?(?:я )?|я недавно )ходила? (ко?|во?|на) [^\W\d_]', re.I)


def _interval(day, phrase):
    if phrase[0].isdigit():
        number, month, *year = phrase.split()
        y = int(year[0]) if year else day.year
        m, d = _MONTHS.index(month) + 1, int(number)
        if not year and (m, d) > (day.month, day.day):
            y -= 1
        start = date(y, m, d)
        return start, start + timedelta(days=1)
    if re.fullmatch(r'в \d{4} году', phrase):
        year = int(phrase.split()[1])
        return date(year, 1, 1), date(year+1, 1, 1)
    if phrase in ('в прошлом году', 'last year'):
        return date(day.year - 1, 1, 1), date(day.year, 1, 1)
    if phrase in ('год назад', 'a year ago'):
        start = date(day.year - 1, day.month, 1)
        return start, (start + timedelta(days=32)).replace(day=1)
    if phrase in ('на прошлой неделе', 'last week'):
        end = day - timedelta(days=day.weekday())
        return end - timedelta(days=7), end
    offset = {'позавчера': 2, 'вчера': 1, 'yesterday': 1, 'сегодня': 0, 'today': 0,
              'завтра': -1, 'послезавтра': -2}.get(phrase, 7)
    start = day - timedelta(days=offset)
    return start, start + timedelta(days=1)


def matches_description(text, reported_at, filters):
    visit = filters.get('visit')
    if visit:
        match = _VISIT.match(' '.join(_DAY.sub(' ', text).split()))
        if not match or visit == 'person' and not match[1].lower().startswith('к'):
            return False
    period = filters.get('described')
    if not period:
        return True
    dates = _DAY.findall(text)
    if len(dates) != 1:
        return False
    zone = ZoneInfo(period['zone'])
    try:
        start, end = _interval(reported_at.astimezone(zone).date(), dates[0].lower())
        return (period['start'].astimezone(zone).date() <= start
                and end <= period['before'].astimezone(zone).date())
    except (ValueError, OverflowError):
        return False
