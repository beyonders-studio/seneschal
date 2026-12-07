"""What a coming selling event is expected to sell, from the past ones, and
each product's share of it."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from hoard import forecasts
from hoard.forecasts import Past
from hoard.records import SellingEvent

TODAY = date(2026, 12, 7)


def _event(title: str, start: date, days: int = 2, **fields: Any) -> SellingEvent:
    return SellingEvent(
        organization_id=1,
        event_id=1,
        title=title,
        starts_at=datetime(start.year, start.month, start.day, 9, tzinfo=UTC),
        ends_at=datetime(start.year, start.month, start.day, 18, tzinfo=UTC) + timedelta(days - 1),
        **fields,
    )


def test_an_event_runs_on_its_days_in_utc_and_its_series_leaves_out_its_year():
    ends_at_midnight = _event("Fall Con 2026", TODAY)
    ends_at_midnight.ends_at = datetime(2026, 12, 9, tzinfo=UTC)
    assert forecasts.days(ends_at_midnight) == (TODAY, date(2026, 12, 8))
    assert forecasts.series("PAX West 2025") == forecasts.series("pax west '26") == "pax west"
    assert forecasts.series("Saturday Market #3") == "saturday market"
    assert forecasts.weight(TODAY - timedelta(364), TODAY) == Decimal("0.5")


def test_an_event_is_forecast_from_its_editions_scaled_by_size_else_per_attendee_day():
    then = TODAY - timedelta(400)
    past = [
        # 1,000 people at one table over two days sold 100; 2,000 at two sold 300.
        Past(_event("Fall Con 2025", then, attendance_low=1000, attendance_high=1000, tables=1),
             Decimal(100), Decimal(3)),
        Past(_event("Fall Con 2024", then, attendance_low=1500, attendance_high=2500, tables=2),
             Decimal(300), Decimal(1)),
        # Says nothing of attendance, so nothing per attendee.
        Past(_event("Spring market", then, days=1), Decimal(50), Decimal(1)),
    ]  # fmt: skip

    # Planned for the top of its range: 400 and 300 by its editions, the latest counting three times.
    coming = _event("Fall Con 2026", TODAY, attendance_low=1000, attendance_high=2000, tables=2)
    assert forecasts.forecast(coming, past) == Decimal(1200 + 300) / 4

    # No series: 600 sold to 10,000 attendee-days, the weights counted in.
    fair = _event("New fair", TODAY, days=1, attendance_low=500, attendance_high=600)
    assert forecasts.forecast(fair, past) == Decimal("36")
    assert forecasts.forecast(fair, []) == 0


def test_a_share_is_of_what_still_sells_with_later_events_counting_more():
    brew, cake, retired = 1, 2, 3
    sold = {10: {brew: Decimal(40), cake: Decimal(10), retired: Decimal(50)}}
    assert forecasts.shares(sold, {10: Decimal(1)}, {brew, cake}) == {
        brew: Decimal("0.8"),
        cake: Decimal("0.2"),
    }
    sold = {10: {brew: Decimal(10)}, 11: {cake: Decimal(10)}}
    assert forecasts.shares(sold, {10: Decimal(3), 11: Decimal(1)}, {brew, cake}) == {
        brew: Decimal("0.75"),
        cake: Decimal("0.25"),
    }
