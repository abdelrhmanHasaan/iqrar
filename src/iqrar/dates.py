"""Arabic date and time recognition.

Dates in Arabic messages arrive in at least six shapes: a numeric date
(١٥/٣/٢٠٢٦), a day with a month name (١٥ مارس), a relative word (امبارح,
بكرة), a weekday (يوم السبت), a clock time with a period word (٤ العصر), and
plain digits next to a colon (٧:٣٠).

Each recogniser returns a mention carrying its span and a confidence, because
"يوم السبت" is a weaker fact than "٢٠٢٦-٠٣-١٥": the first one depends on when
the sentence was written, and the reviewer deserves to see that difference.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, time, timedelta

from .arabic import Normalized, match_key


def _months() -> dict[str, int]:
    names = {
        1: ("يناير", "كانون الثاني", "جانفي"),
        2: ("فبراير", "شباط", "فيفري"),
        3: ("مارس", "آذار", "اذار"),
        4: ("أبريل", "ابريل", "نيسان", "أفريل"),
        5: ("مايو", "أيار", "ايار", "ماي"),
        6: ("يونيو", "يونية", "حزيران", "جوان"),
        7: ("يوليو", "يولية", "تموز", "جويلية"),
        8: ("أغسطس", "اغسطس", "آب", "اب", "أوت"),
        9: ("سبتمبر", "أيلول", "ايلول"),
        10: ("أكتوبر", "اكتوبر", "تشرين الأول", "تشرين الاول"),
        11: ("نوفمبر", "تشرين الثاني"),
        12: ("ديسمبر", "كانون الأول", "كانون الاول"),
    }
    return {match_key(name): number for number, group in names.items() for name in group}


MONTHS = _months()

# Python's date.weekday(): Monday == 0 ... Sunday == 6.
WEEKDAYS = {
    match_key("الاتنين"): 0,
    match_key("الإثنين"): 0,
    match_key("الاثنين"): 0,
    match_key("الثلاثاء"): 1,
    match_key("الثلاثا"): 1,
    match_key("الأربعاء"): 2,
    match_key("الاربعاء"): 2,
    match_key("الأربعا"): 2,
    match_key("الخميس"): 3,
    match_key("الجمعة"): 4,
    match_key("الجمعه"): 4,
    match_key("السبت"): 5,
    match_key("الأحد"): 6,
    match_key("الاحد"): 6,
}

_RELATIVE_DAYS = {
    match_key("النهارده"): 0,
    match_key("النهاردة"): 0,
    match_key("اليوم"): 0,
    match_key("دلوقتي"): 0,
    match_key("امبارح"): -1,
    match_key("إمبارح"): -1,
    match_key("امس"): -1,
    match_key("أمس"): -1,
    match_key("اول امبارح"): -2,
    match_key("أول امبارح"): -2,
    match_key("بكرة"): 1,
    match_key("بكره"): 1,
    match_key("غدا"): 1,
    match_key("غداً"): 1,
    match_key("بعد بكرة"): 2,
    match_key("بعد بكره"): 2,
}

_MONTH_BACK = {match_key(w) for w in ("الشهر اللي فات", "الشهر الماضي", "الشهر الفايت", "شهر اللي فات")}
_MONTH_FORWARD = {match_key(w) for w in ("الشهر الجاي", "الشهر القادم", "الشهر الجديد")}

_NEXT = {match_key(w) for w in ("الجاي", "الجاية", "القادم", "القادمة", "اللي جاي", "اللي جاية", "المقبل")}
_PREV = {match_key(w) for w in ("اللي فات", "اللي فاتت", "الماضي", "الماضية", "الفايت")}

# period word -> ("am" | "pm" | fixed hour)
_PERIODS: dict[str, str | int] = {
    match_key("الصبح"): "am",
    match_key("صبح"): "am",
    match_key("صباحا"): "am",
    match_key("صباحاً"): "am",
    match_key("الفجر"): "am",
    match_key("الصباح"): "am",
    match_key("الظهر"): 12,
    match_key("العصر"): "pm",
    match_key("بعد الظهر"): "pm",
    match_key("مساء"): "pm",
    match_key("مساءا"): "pm",
    match_key("مساءً"): "pm",
    match_key("بالليل"): "night",
    match_key("الليل"): "night",
    match_key("العشاء"): "night",
    match_key("العشا"): "night",
    match_key("المغرب"): "night",
}

_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})\s*[/\-.]\s*(\d{1,2})(?:\s*[/\-.]\s*(\d{2,4}))?(?!\d)")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DAY_MONTH = re.compile(r"(?<!\d)(\d{1,2})\s+([^\W\d_]+)")
_MONTH_DAY = re.compile(r"([^\W\d_]+)\s+(\d{1,2})(?!\d)")
_CLOCK = re.compile(r"(?<!\d)(\d{1,2})\s*:\s*(\d{2})(?!\d)")


@dataclass(frozen=True, slots=True)
class DateMention:
    """A date found in a text."""

    value: date
    start: int
    end: int
    raw: str
    kind: str
    confidence: float


@dataclass(frozen=True, slots=True)
class TimeMention:
    """A clock time found in a text."""

    value: time
    start: int
    end: int
    raw: str
    kind: str
    confidence: float


def _resolve_year(day: int, month: int, year: int | None, today: date) -> date | None:
    """Pick a year for a day/month pair that did not name one.

    Records are usually about something that already happened, so a bare
    day/month that would land more than 60 days in the future is read as last
    year's date. This is a guess, and it is the guess most likely to be wrong in
    a text that means "next January", which is why a bare date carries a lower
    confidence than an explicit one.
    """
    if year is not None:
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return None
    if (candidate - today).days > 60:
        try:
            candidate = date(today.year - 1, month, day)
        except ValueError:
            return None
    return candidate


def _raw(norm: Normalized, start: int, end: int) -> str:
    raw_start, raw_end = norm.span(start, end)
    return norm.raw[raw_start:raw_end]


def scan_dates(norm: Normalized, today: date) -> list[DateMention]:
    """Find every date in a normalised text, most explicit patterns first."""
    found: list[DateMention] = []

    for match in _ISO_DATE.finditer(norm.text):
        try:
            value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            continue
        found.append(
            DateMention(value, match.start(), match.end(), _raw(norm, match.start(), match.end()), "iso", 0.95)
        )

    for match in _NUMERIC_DATE.finditer(norm.text):
        day, month = int(match.group(1)), int(match.group(2))
        if day > 31 or month > 12:
            day, month = month, day
        if not (1 <= day <= 31 and 1 <= month <= 12):
            continue
        year = int(match.group(3)) if match.group(3) else None
        resolved = _resolve_year(day, month, year, today)
        if resolved is None:
            continue
        confidence = 0.95 if year else 0.8
        found.append(DateMention(resolved, match.start(), match.end(), _raw(norm, match.start(), match.end()), "numeric", confidence))

    for match in _DAY_MONTH.finditer(norm.text):
        month_number = MONTHS.get(match_key(match.group(2)))
        day_number = int(match.group(1))
        if month_number is None or not 1 <= day_number <= 31:
            continue
        resolved = _resolve_year(day_number, month_number, None, today)
        if resolved is None:
            continue
        found.append(DateMention(resolved, match.start(), match.end(), _raw(norm, match.start(), match.end()), "day-month", 0.85))

    for match in _MONTH_DAY.finditer(norm.text):
        month_number = MONTHS.get(match_key(match.group(1)))
        day_number = int(match.group(2))
        if month_number is None or not 1 <= day_number <= 31:
            continue
        resolved = _resolve_year(day_number, month_number, None, today)
        if resolved is None:
            continue
        found.append(DateMention(resolved, match.start(), match.end(), _raw(norm, match.start(), match.end()), "month-day", 0.85))

    tokens = norm.tokens()
    for index, token in enumerate(tokens):
        key = token.text
        # Two-word phrases first: "بعد بكرة" is two days out, "بكرة" is one, and
        # "أول امبارح" is two days back, so the shorter match would win wrongly.
        phrase = None
        consumed = 1
        if index + 1 < len(tokens):
            pair = match_key(token.text + " " + tokens[index + 1].text)
            if pair in _RELATIVE_DAYS:
                phrase, consumed = pair, 2
        if phrase is None and token.text in _RELATIVE_DAYS:
            phrase = token.text
        if phrase is not None:
            span_start = token.start
            day_value = today + timedelta(days=_RELATIVE_DAYS[phrase])
            end = tokens[index + consumed - 1].end
            found.append(DateMention(day_value, span_start, end, _raw(norm, span_start, end), "relative", 0.9))
            continue
        if key in (match_key("الشهر"), match_key("شهر")) and index + 2 < len(tokens):
            three = match_key(" ".join(t.text for t in tokens[index : index + 3]))
            two = match_key(" ".join(t.text for t in tokens[index : index + 2]))
            if three in _MONTH_BACK or two in _MONTH_BACK:
                month = today.month - 1 or 12
                year = today.year if today.month > 1 else today.year - 1
                day = min(today.day, calendar.monthrange(year, month)[1])
                end = tokens[index + (2 if three in _MONTH_BACK else 1)].end
                found.append(DateMention(date(year, month, day), token.start, end, _raw(norm, token.start, end), "relative-month", 0.7))
            elif two in _MONTH_FORWARD:
                month = today.month % 12 + 1
                year = today.year + (1 if today.month == 12 else 0)
                day = min(today.day, calendar.monthrange(year, month)[1])
                end = tokens[index + 2].end
                found.append(DateMention(date(year, month, day), token.start, end, _raw(norm, token.start, end), "relative-month", 0.6))

    for index, token in enumerate(tokens):
        weekday = WEEKDAYS.get(token.text)
        if weekday is None:
            continue
        span_start = token.start
        if index > 0 and tokens[index - 1].text in (match_key("يوم"), match_key("يومًا")):
            span_start = tokens[index - 1].start
        qualifier = ""
        end = token.end
        for extra in (2, 1):
            if index + extra < len(tokens):
                phrase = match_key(" ".join(t.text for t in tokens[index + 1 : index + 1 + extra]))
                if phrase in _NEXT or phrase in _PREV:
                    qualifier = phrase
                    end = tokens[index + extra].end
                    break
        if qualifier in _PREV:
            delta = -((today.weekday() - weekday) % 7) - 7
        elif qualifier in _NEXT:
            delta = ((weekday - today.weekday()) % 7) + 7
        else:
            delta = -((today.weekday() - weekday) % 7)
        weekday_value = today + timedelta(days=delta)
        found.append(DateMention(weekday_value, span_start, end, _raw(norm, span_start, end), "weekday", 0.65))

    found.sort(key=lambda mention: (mention.start, -(mention.end - mention.start)))
    return found


def _apply_period(hour: int, period: str | int | None) -> int:
    if period is None:
        return hour
    if isinstance(period, int):
        return period if hour in (0, 12) else period + hour % 12 - (12 if hour > 12 else 0)
    if period == "am":
        return 0 if hour == 12 else hour
    if period == "night":
        return 0 if hour == 12 else (hour + 12 if hour < 12 else hour)
    if hour == 12:
        return 12
    if hour > 12:
        return hour
    return hour + 12


def scan_times(norm: Normalized) -> list[TimeMention]:
    """Find every clock time in a normalised text."""
    found: list[TimeMention] = []
    tokens = norm.tokens()

    for match in _CLOCK.finditer(norm.text):
        hour, minute = int(match.group(1)), int(match.group(2))
        if hour > 23 or minute > 59:
            continue
        period: str | int | None = None
        tail = match_key(norm.text[match.end() : match.end() + 24].strip().split(" ")[0]) if norm.text[match.end() :].strip() else ""
        if tail in _PERIODS:
            period = _PERIODS[tail]
        hour = _apply_period(hour, period)
        found.append(TimeMention(time(hour, minute), match.start(), match.end(), _raw(norm, match.start(), match.end()), "clock", 0.9))

    for index, token in enumerate(tokens):
        if token.text not in (match_key("الساعة"), match_key("الساعه"), match_key("الساعه")):
            continue
        span_start = token.start
        if index + 1 >= len(tokens):
            continue
        hour_token = tokens[index + 1]
        if not hour_token.text.isdigit():
            continue
        hour = int(hour_token.text)
        if hour > 24:
            continue
        minute = 0
        end = hour_token.end
        period = None
        cursor = index + 2
        if cursor < len(tokens):
            follower = tokens[cursor].text
            if follower in (match_key("ونص"), match_key("والنص")):
                minute = 30
                end = tokens[cursor].end
                cursor += 1
            elif follower in (match_key("والربع"), match_key("وربع")):
                minute = 15
                end = tokens[cursor].end
                cursor += 1
            elif follower in (match_key("والثلث"), match_key("وتلت")):
                minute = 20
                end = tokens[cursor].end
                cursor += 1
        if cursor < len(tokens):
            phrase_end = cursor
            phrase = ""
            for extra in range(0, 3):
                if cursor + extra >= len(tokens):
                    break
                candidate = match_key(" ".join(t.text for t in tokens[cursor : cursor + extra + 1]))
                if candidate in _PERIODS:
                    phrase = candidate
                    phrase_end = cursor + extra
            if phrase:
                period = _PERIODS[phrase]
                end = tokens[phrase_end].end
        hour = _apply_period(hour, period)
        if hour == 24:
            hour = 0
        if hour > 23:
            continue
        found.append(TimeMention(time(hour, minute), span_start, end, _raw(norm, span_start, end), "spelled", 0.85 if period else 0.6))

    found.sort(key=lambda mention: (mention.start, -(mention.end - mention.start)))
    return found
