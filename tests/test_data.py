"""Checks for true wait age, one park state and the refresh button."""

import asyncio
import time
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import data

ET = ZoneInfo("America/New_York")


def now_at(hour: int, minute: int = 0, day: int = 14) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ET)


def ride(minutes_ago: int = 0, wait: int | None = 30, status: str = "OPERATING") -> dict:
    return {
        "status": status,
        "wait": wait,
        "updated_at": (now_at(15) - timedelta(minutes=minutes_ago)).timestamp(),
    }


def live(now: datetime, count: int = 4, minutes_ago: int = 5) -> dict:
    return {
        "rides": [ride(minutes_ago, 30) for _ in range(count)],
        "wait_at": now.timestamp() - minutes_ago * 60,
    }


def hours(now: datetime, opens: int = 9, closes: int = 22, closed: bool = False) -> dict:
    return {
        "closed": closed,
        "opens": None if closed else now.replace(hour=opens, minute=0, second=0, microsecond=0),
        "closes": None if closed else now.replace(hour=closes, minute=0, second=0, microsecond=0),
        "next_open_date": None,
    }


class WaitAgeTests(unittest.TestCase):
    def test_wait_time_uses_the_newest_ride_update(self):
        rides = [
            ride(minutes_ago=24),
            ride(minutes_ago=20),
            ride(minutes_ago=22),
            ride(minutes_ago=21),
            ride(minutes_ago=240),
        ]
        at = data.wait_time(rides, fallback=now_at(15).timestamp())
        age = now_at(15).timestamp() - at
        self.assertGreaterEqual(age, 20 * 60)
        self.assertLess(age, 21 * 60)

    def test_a_newest_update_a_few_minutes_old_is_live(self):
        now = now_at(15)
        status = data.status_payload(now.timestamp() - 4 * 60, False, now=now.timestamp())
        self.assertEqual(status["state"], "live")

    def test_no_posted_waits_falls_back_to_fetch_time(self):
        rides = [ride(wait=None, status="CLOSED")]
        at = data.wait_time(rides, fallback=123.0)
        self.assertEqual(at, 123.0)

    def test_a_stale_copy_never_looks_live(self):
        now = now_at(15)
        status = data.status_payload(now.timestamp() - 10, True, now=now.timestamp())
        self.assertEqual(status["state"], "cached")
        self.assertTrue(status["label"].startswith("Cached"))

    def test_old_waits_are_cached(self):
        now = now_at(15)
        status = data.status_payload(now.timestamp() - 25 * 60, False, now=now.timestamp())
        self.assertEqual(status["state"], "cached")
        self.assertTrue(status["label"].startswith("Cached"))

    def test_fresh_waits_are_live(self):
        now = now_at(15)
        status = data.status_payload(now.timestamp() - 30, False, now=now.timestamp())
        self.assertEqual(status["state"], "live")
        self.assertTrue(status["label"].startswith("Live"))

    def test_world_status_uses_wait_age(self):
        status = data.world_status({
            "mk": {"fetched_at": 1_700_000_000.0, "wait_at": 1_600_000_000.0, "stale": False},
        })
        self.assertEqual(status["state"], "cached")

    def test_world_status_ignores_a_closed_park(self):
        now = time.time()
        status = data.world_status({
            "mk": {"wait_at": now - 60, "fetched_at": now, "stale": False, "state": {"state": "open"}},
            "ak": {"wait_at": now - 25 * 60, "fetched_at": now, "stale": False, "state": {"state": "closed"}},
        })
        self.assertEqual(status["state"], "live")

    def test_world_status_ignores_a_park_before_opening(self):
        now = time.time()
        status = data.world_status({
            "mk": {"wait_at": now - 60, "fetched_at": now, "stale": False, "state": {"state": "open"}},
            "ak": {"wait_at": now - 25 * 60, "fetched_at": now, "stale": False, "state": {"state": "before"}},
        })
        self.assertEqual(status["state"], "live")

    def test_world_status_ignores_a_stale_closed_park(self):
        now = time.time()
        status = data.world_status({
            "mk": {"wait_at": now - 60, "fetched_at": now, "stale": False, "state": {"state": "open"}},
            "ak": {"wait_at": now - 25 * 60, "fetched_at": now, "stale": True, "state": {"state": "closed"}},
        })
        self.assertEqual(status["state"], "live")

    def test_world_status_counts_every_park_when_all_are_closed(self):
        now = time.time()
        status = data.world_status({
            "mk": {"wait_at": now - 60, "fetched_at": now, "stale": False, "state": {"state": "closed"}},
            "ak": {"wait_at": now - 25 * 60, "fetched_at": now, "stale": False, "state": {"state": "closed"}},
        })
        self.assertEqual(status["state"], "cached")


class RequestStatusTests(unittest.TestCase):
    def setUp(self):
        data.reset_status()

    def tearDown(self):
        data.reset_status()

    def test_request_status_ignores_a_closed_park(self):
        now = time.time()
        data.note_status("mk", now - 60, False, open_now=True)
        data.note_status("ak", now - 25 * 60, False, open_now=False)
        status = data.request_status()
        self.assertEqual(status["state"], "live")

    def test_request_status_is_cached_when_every_park_is_closed(self):
        now = time.time()
        data.note_status("mk", now - 25 * 60, False, open_now=False)
        status = data.request_status()
        self.assertEqual(status["state"], "cached")

    def test_park_view_notes_a_closed_park_for_chat_status(self):
        now = time.time()
        live = {
            "key": "ak",
            **data.PARKS["ak"],
            "rides": [],
            "restaurants": [],
            "stats": data.ride_stats([]),
            "wait_at": now - 25 * 60,
            "fetched_at": now,
            "stale": False,
        }
        data.note_status("mk", now - 30, False, open_now=True)
        with mock.patch.object(data, "park_live", AsyncMock(return_value=live)), \
             mock.patch.object(data, "park_schedule", AsyncMock(return_value=[])):
            asyncio.run(data.park_view("ak"))
        status = data.request_status()
        self.assertEqual(status["state"], "live")


class _Response:
    status_code = 200

    def json(self):
        return {"liveData": []}


class _Client:
    """A stand-in for the park API that counts how often it is asked."""

    def __init__(self):
        self.calls = 0

    async def get(self, url):
        self.calls += 1
        return _Response()


class RefreshTests(unittest.TestCase):
    def setUp(self):
        data._cache.clear()
        data.start_refresh(False)
        self.old_client = data._http_client
        self.client = _Client()
        data._http_client = self.client

    def tearDown(self):
        data._cache.clear()
        data.start_refresh(False)
        data._http_client = self.old_client

    def fetch(self, force=False):
        with mock.patch.object(data, "_write_disk"):
            return asyncio.run(data._fetch("test-refresh", "entity/x/live", 60, force=force))

    def test_a_second_read_uses_the_cache(self):
        self.fetch()
        self.fetch()
        self.assertEqual(self.client.calls, 1)

    def test_force_reads_the_park_again(self):
        self.fetch()
        self.fetch(force=True)
        self.assertEqual(self.client.calls, 2)

    def test_start_refresh_covers_the_rest_of_the_request(self):
        self.fetch()
        data.start_refresh(True)
        self.fetch()
        self.assertEqual(self.client.calls, 2)
        data.start_refresh(False)
        self.fetch()
        self.assertEqual(self.client.calls, 2)


class ParkStateTests(unittest.TestCase):
    def test_open_during_posted_hours(self):
        now = now_at(15)
        state = data.park_state(hours(now), now=now)
        self.assertEqual(state["state"], "open")
        self.assertEqual(state["label"], "Open now")

    def test_before_opening(self):
        now = now_at(7)
        info = hours(now, opens=9)
        self.assertEqual(data.park_state(info, now=now)["state"], "before")

    def test_closed_after_hours_without_live_rides(self):
        now = now_at(23)
        info = hours(now, closes=22)
        self.assertEqual(data.park_state(info, now=now)["state"], "closed")

    def test_live_rides_do_not_override_posted_closing_hours(self):
        now = now_at(22, 35)
        info = hours(now, opens=9, closes=18)
        state = data.park_state(info, now=now, live=live(now, count=12, minutes_ago=10))
        self.assertEqual(state["state"], "closed")
        self.assertEqual(state["label"], "Closed for today")
        self.assertEqual(state["detail"], "Closed at 6:00 PM")

    def test_live_rides_before_posted_opening_can_show_open(self):
        now = now_at(7)
        info = hours(now, opens=9, closes=22)
        state = data.park_state(info, now=now, live=live(now, count=12, minutes_ago=1))
        self.assertEqual(state["state"], "open")
        self.assertEqual(state["detail"], "until 10:00 PM")

    def test_missing_hours_with_live_rides_show_open(self):
        now = now_at(15)
        state = data.park_state(None, now=now, live=live(now, count=12, minutes_ago=1))
        self.assertEqual(state["state"], "open")
        self.assertEqual(state["detail"], "hours not posted")

    def test_old_waits_do_not_keep_a_closed_park_open(self):
        now = now_at(23)
        info = hours(now, closes=22)
        state = data.park_state(info, now=now, live=live(now, count=12, minutes_ago=180))
        self.assertEqual(state["state"], "closed")

    def test_cached_data_does_not_keep_a_closed_park_open(self):
        now = now_at(23)
        info = hours(now, closes=22)
        cached = {**live(now, count=12, minutes_ago=5), "stale": True}
        self.assertEqual(data.park_state(info, now=now, live=cached)["state"], "closed")

    def test_two_rides_are_not_enough_to_open_a_park(self):
        now = now_at(23)
        info = hours(now, closes=22)
        state = data.park_state(info, now=now, live=live(now, count=2, minutes_ago=5))
        self.assertEqual(state["state"], "closed")

    def test_missing_hours_are_unknown_not_closed(self):
        state = data.park_state(None, now=now_at(15))
        self.assertEqual(state["state"], "unknown")
        self.assertEqual(state["label"], "Hours not posted")

    def test_closed_day_still_says_closed(self):
        now = now_at(15)
        state = data.park_state(hours(now, closed=True), now=now)
        self.assertEqual(state["state"], "closed")
        self.assertEqual(state["label"], "Closed today")


class DayInfoTests(unittest.TestCase):
    def test_next_open_skips_a_party_day(self):
        schedule = [
            {"date": "2026-12-13", "type": "TICKETED_EVENT", "description": "Party night"},
            {
                "date": "2026-12-14",
                "type": "OPERATING",
                "openingTime": "2026-12-14T09:00:00-05:00",
                "closingTime": "2026-12-14T22:00:00-05:00",
            },
        ]
        info = data.day_info(schedule, date(2026, 12, 13))
        self.assertTrue(info["closed"])
        self.assertEqual(info["next_open_date"], "2026-12-14")


class BestWindowTests(unittest.TestCase):
    def test_window_does_not_run_past_close(self):
        now = now_at(20)
        info = hours(now, opens=9, closes=21)
        profile = {"hours": {hour: 10 for hour in range(9, 22)}}
        window = data.best_window(profile, info, now=now)
        self.assertIsNotNone(window)
        self.assertLessEqual(window["end"], info["closes"])

    def test_midnight_close_has_a_window(self):
        now = now_at(20)
        info = hours(now, opens=9, closes=22)
        info["closes"] = datetime(2026, 12, 15, 0, 0, tzinfo=ET)
        profile = {"hours": {hour: 20 for hour in range(9, 24)}}
        profile["hours"][22] = 5
        profile["hours"][23] = 5
        window = data.best_window(profile, info, now=now)
        self.assertIsNotNone(window)
        self.assertEqual(window["start"].hour, 22)
        self.assertEqual(window["end"], info["closes"])


if __name__ == "__main__":
    unittest.main()
