"""Dates and times: the six shapes an Arabic date arrives in."""

from __future__ import annotations

import unittest
from datetime import date, time

from iqrar.arabic import normalize
from iqrar.dates import scan_dates, scan_times

TODAY = date(2026, 12, 21)  # a Monday


def dates(text: str) -> list[date]:
    return [item.value for item in scan_dates(normalize(text), TODAY)]


def times(text: str) -> list[time]:
    return [item.value for item in scan_times(normalize(text))]


class RelativeDayTests(unittest.TestCase):
    def test_today(self) -> None:
        self.assertEqual(dates("دفعت النهارده")[0], date(2026, 12, 21))

    def test_yesterday(self) -> None:
        self.assertEqual(dates("دفعت امبارح")[0], date(2026, 12, 20))

    def test_day_before_yesterday(self) -> None:
        self.assertEqual(dates("اول امبارح")[0], date(2026, 12, 19))

    def test_tomorrow(self) -> None:
        self.assertEqual(dates("بكرة الصبح")[0], date(2026, 12, 22))

    def test_day_after_tomorrow(self) -> None:
        self.assertEqual(dates("بعد بكرة")[0], date(2026, 12, 23))

    def test_last_month_uses_month_arithmetic(self) -> None:
        self.assertEqual(dates("الشهر اللي فات دفعت")[0], date(2026, 11, 21))


class WeekdayTests(unittest.TestCase):
    def test_bare_weekday_is_the_most_recent_one(self) -> None:
        self.assertEqual(dates("يوم السبت")[0], date(2026, 12, 19))

    def test_today_counts_as_itself(self) -> None:
        self.assertEqual(dates("الاتنين")[0], date(2026, 12, 21))

    def test_next_week(self) -> None:
        self.assertEqual(dates("الخميس الجاي")[0], date(2026, 12, 31))

    def test_previous_week(self) -> None:
        self.assertEqual(dates("السبت اللي فات")[0], date(2026, 12, 12))

    def test_weekday_is_less_confident_than_an_explicit_date(self) -> None:
        weekday = scan_dates(normalize("يوم السبت"), TODAY)[0]
        explicit = scan_dates(normalize("2026-12-19"), TODAY)[0]
        self.assertLess(weekday.confidence, explicit.confidence)


class ExplicitDateTests(unittest.TestCase):
    def test_iso(self) -> None:
        self.assertEqual(dates("2026-03-15")[0], date(2026, 3, 15))

    def test_day_slash_month_slash_year(self) -> None:
        self.assertEqual(dates("١٥/٠٣/٢٠٢٦")[0], date(2026, 3, 15))

    def test_two_digit_year(self) -> None:
        self.assertEqual(dates("15/3/26")[0], date(2026, 3, 15))

    def test_day_and_month_name(self) -> None:
        self.assertEqual(dates("يوم ١٥ مارس")[0], date(2026, 3, 15))

    def test_month_name_then_day(self) -> None:
        self.assertEqual(dates("مارس 15")[0], date(2026, 3, 15))

    def test_levantine_month_name(self) -> None:
        self.assertEqual(dates("١٥ آذار")[0], date(2026, 3, 15))

    def test_bare_date_more_than_sixty_days_ahead_reads_as_last_year(self) -> None:
        # 5 January is three weeks away from 21 December, but 2027-01-05 is more
        # than 60 days out, so the documented rule picks 2026-01-05.
        self.assertEqual(dates("٥ يناير")[0], date(2026, 1, 5))


class TimeTests(unittest.TestCase):
    def test_clock_time(self) -> None:
        self.assertEqual(times("الساعة 7:30")[0], time(7, 30))

    def test_hour_with_afternoon_word(self) -> None:
        self.assertEqual(times("الساعة ٤ العصر")[0], time(16, 0))

    def test_hour_with_morning_word(self) -> None:
        self.assertEqual(times("الساعة ١٠ الصبح")[0], time(10, 0))

    def test_half_past(self) -> None:
        self.assertEqual(times("الساعة ٧ ونص بالليل")[0], time(19, 30))

    def test_quarter_past(self) -> None:
        self.assertEqual(times("الساعة ٥ والربع")[0], time(5, 15))

    def test_noon_needs_an_hour_to_be_a_time(self) -> None:
        self.assertEqual(times("الساعة ١٢ الظهر")[0], time(12, 0))

    def test_a_bare_period_word_is_not_a_time(self) -> None:
        # "الظهر" or "المغرب" alone could be a time, a country or a meal; the
        # extractor refuses to guess and leaves the field for the reviewer.
        self.assertEqual(times("ميعادنا الظهر"), [])

    def test_twelve_at_night_is_midnight(self) -> None:
        self.assertEqual(times("الساعة ١٢ بالليل")[0], time(0, 0))


if __name__ == "__main__":
    unittest.main()
