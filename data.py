"""Mickey data layer.

Live wait times, opening hours and typical-by-hour history for Walt Disney World,
read from the free ThemeParks.wiki API (https://themeparks.wiki/api).

Everything is cached in memory with a disk copy, so a weak signal in the park
falls back to the last good answer instead of an error.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import time
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

API = "https://api.themeparks.wiki/v1"
DESTINATION = "e957da41-3552-4cf6-b636-5babc5cbc4e5"  # Walt Disney World Resort
ET = ZoneInfo("America/New_York")
# Hosts with a read-only disk set MICKEY_CACHE_DIR to a writable place such as /tmp.
CACHE_DIR = Path(os.environ.get("MICKEY_CACHE_DIR") or (Path(__file__).parent / "data" / "cache"))

PARKS: dict[str, dict] = {
    "mk": {
        "id": "75ea578a-adc8-4116-a54d-dccb60765ef9",
        "name": "Magic Kingdom",
        "badge": "MK",
        "tone": "#9d8cff",
    },
    "epcot": {
        "id": "47f90d2c-e191-4239-a466-5892ef59a88b",
        "name": "EPCOT",
        "badge": "EP",
        "tone": "#6cc6ff",
    },
    "hs": {
        "id": "288747d1-8b4f-4a64-867e-ea7c9b27bad8",
        "name": "Hollywood Studios",
        "badge": "HS",
        "tone": "#ff8f7a",
    },
    "ak": {
        "id": "1c84a229-8862-4648-9c71-378ddd2c7693",
        "name": "Animal Kingdom",
        "badge": "AK",
        "tone": "#74d68a",
    },
    "tl": {
        "id": "b070cbc5-feaa-4b87-a8c1-f94cca037a18",
        "name": "Typhoon Lagoon",
        "badge": "TL",
        "tone": "#5fe0d3",
    },
    "bb": {
        "id": "ead53ea5-22e5-4095-9a83-8c29300d7c63",
        "name": "Blizzard Beach",
        "badge": "BB",
        "tone": "#8fdcff",
    },
}
MAIN_PARKS = ["mk", "epcot", "hs", "ak"]
PARK_BY_ID = {p["id"]: key for key, p in PARKS.items()}


class DataError(Exception):
    """The park API could not be reached and no cached copy exists."""


_http_client: httpx.AsyncClient | None = None
_cache: dict[str, dict] = {}


def _http() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0),
            headers={"User-Agent": "Mickey/1.0 (onsite Disney World companion)"},
        )
    return _http_client


def _disk_path(key: str) -> Path:
    return CACHE_DIR / (re.sub(r"[^a-zA-Z0-9._-]+", "_", key)[:120] + ".json")


def _read_disk(key: str) -> tuple:
    """The cached payload and the time it was saved, when known."""
    path = _disk_path(key)
    try:
        raw = json.loads(path.read_text())
    except Exception:
        return None, None
    if isinstance(raw, dict) and "saved_at" in raw and "data" in raw:
        return raw["data"], raw.get("saved_at")
    # Older caches hold the bare payload. The file time is a fair guess.
    try:
        return raw, path.stat().st_mtime
    except Exception:
        return raw, None


def _write_disk(key: str, payload: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _disk_path(key).write_text(
            json.dumps({"saved_at": time.time(), "data": payload})
        )
    except Exception:
        pass


async def _fetch(key: str, path: str, ttl: float, force: bool = False) -> dict:
    """Return {data, at, stale} for an API path, cached for ttl seconds.

    force=True skips the cache, so the refresh button asks the parks again.
    """
    now = time.time()
    entry = _cache.get(key)
    if force or _force_fetch.get():
        entry = None
    if entry and entry["exp"] > now:
        return entry
    try:
        response = await _http().get(f"{API}/{path}")
        if response.status_code != 200:
            raise DataError(f"ThemeParks.wiki returned {response.status_code}")
        payload = response.json()
        entry = {"data": payload, "at": now, "stale": False, "exp": now + ttl}
        _cache[key] = entry
        _write_disk(key, payload)
        return entry
    except Exception as exc:
        if entry and entry.get("data"):
            entry = {**entry, "stale": True, "exp": time.time() + 30}
            _cache[key] = entry
            return entry
        disk, saved_at = _read_disk(key)
        if disk is not None:
            entry = {"data": disk, "at": saved_at, "stale": True, "exp": now + 30}
            _cache[key] = entry
            return entry
        raise DataError(str(exc)) from exc


# ---------------------------------------------------------------- data age

# Older than this and the waits are called cached, not live. ThemeParks.wiki
# posts new waits about every five minutes, so a fresh check can be a few
# minutes behind and still be current.
LIVE_WINDOW = 360

# A request can ask every data read to skip the cache.
_force_fetch: ContextVar[bool] = ContextVar("mickey_force_fetch", default=False)


def start_refresh(force: bool = True) -> None:
    """Make the rest of this request read the parks again, not the cache."""
    _force_fetch.set(force)

# One question can read parks through several helpers. This holds each park's
# wait age seen during that question. A ContextVar keeps requests apart.
_status: ContextVar[dict | None] = ContextVar("mickey_data_status", default=None)


def reset_status() -> None:
    # A dict, not None, so gathered tasks share it and their notes survive.
    _status.set({})


def note_status(park: str, at: float | None, stale: bool, open_now: bool = True) -> None:
    """Remember one park's data age for this request."""
    status = _status.get()
    if status is None:
        status = {}
        _status.set(status)
    status[park] = {"at": at, "stale": bool(stale), "open_now": bool(open_now)}


def _state_active(state: dict | None) -> bool:
    """False when posted hours say a park is closed or not open yet."""
    return ((state or {}).get("state") or "open") not in ("closed", "before")


def age_words(age: int) -> str:
    if age < 60:
        return "just now"
    minutes = age // 60
    if minutes < 60:
        return f"{minutes} min ago"
    hours, rest = divmod(minutes, 60)
    if rest and hours < 6:
        return f"{hours} h {rest} min ago"
    return f"{hours} h ago"


def status_payload(at: float | None, stale: bool, now: float | None = None) -> dict:
    """Live or cached, how old it is, and a label the page can show."""
    now = time.time() if now is None else now
    age = max(0, int(now - at)) if at else None
    cached = bool(stale) or (age is not None and age > LIVE_WINDOW)
    if age is None:
        return {
            "state": "unknown",
            "at": None,
            "age": None,
            "stale": True,
            "label": "Cached · update time unknown" if stale else "Update time unknown",
        }
    start = "Cached" if cached else "Live"
    return {
        "state": "cached" if cached else "live",
        "at": at,
        "age": age,
        "stale": bool(stale),
        "label": f"{start} · updated {age_words(age)}",
    }


def world_status(world: dict[str, dict]) -> dict:
    """The age of the oldest open park in a world snapshot.

    Closed and not-yet-open parks do not count, so a closed park with old
    waits cannot make fresh data look cached. When every park is closed, all
    of them count again.
    """
    parks = list((world or {}).values())
    if not parks:
        return {
            "state": "unknown",
            "at": None,
            "age": None,
            "stale": True,
            "label": "No live data",
        }
    active = [p for p in parks if _state_active(p.get("state"))] or parks
    ats = [p.get("wait_at") or p.get("fetched_at") for p in active]
    ats = [a for a in ats if a]
    stale = any(p.get("stale") for p in active)
    return status_payload(min(ats) if ats else None, stale)


def ticker_rows(world: dict[str, dict], parks: list[str] | None = None) -> list[dict]:
    """Every ride with a posted wait, park by park, longest wait first.

    Rides only: character meets and shows are typed SHOW by the park feed, so
    they stay out even when they post a wait.
    """
    rows: list[dict] = []
    for key in (parks or MAIN_PARKS):
        park = (world or {}).get(key)
        if not park:
            continue
        rides = [
            ride for ride in park.get("rides", [])
            if ride.get("wait") is not None
            and (ride.get("status") or "").upper() == "OPERATING"
            and (ride.get("type") or "").upper() == "ATTRACTION"
        ]
        rides.sort(key=lambda ride: (-int(ride["wait"]), ride.get("name") or ""))
        rows.extend(
            {"id": ride["id"], "name": ride["name"], "wait": int(ride["wait"]), "park": key}
            for ride in rides
        )
    return rows


def request_status() -> dict | None:
    """The status for the data read during this request, if any."""
    status = _status.get()
    if not status:
        return None
    entries = list(status.values())
    active = [e for e in entries if e.get("open_now")] or entries
    ats = [e.get("at") for e in active if e.get("at")]
    stale = any(e.get("stale") for e in active)
    return status_payload(min(ats) if ats else None, stale)


# ---------------------------------------------------------------- names


def name_key(text: str) -> str:
    """Lowercase, strip trademark marks and punctuation, keep apostrophes."""
    text = text.lower().replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    text = text.replace("&", " and ")
    text = re.sub(r"[\u2122\u00ae\u00a9]", "", text)
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def aliases_for(name: str) -> set[str]:
    full = name_key(name)
    out = {full}
    out.add(re.sub(r"^(the|a|an)\s+", "", full))
    out.add(full.replace("'s", ""))
    out.add(full.replace("'", ""))
    for sep in (" - ", ": ", " starring ", " with ", " at ", " the "):
        head = full.split(sep)[0].strip()
        # "festival of" is too loose: it would catch any festival name.
        if len(head) >= 4 and not head.endswith((" of", " the", " and", " a")):
            out.add(head)
    out.add(re.sub(r"[!:].*$", "", full).strip())
    return {a for a in out if len(a) >= 4}


# ---------------------------------------------------------------- live data


def _epoch(value: str | None) -> float | None:
    """Seconds since the epoch from an API time string."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def wait_time(rides: list[dict], fallback: float | None = None) -> float | None:
    """The newest time any posted wait in this park changed.

    A fetch time only says when this app asked. The park's `lastUpdated` says
    when a wait actually changed. The newest one shows how fresh the park feed
    is: when every posted wait is hours old, the feed is old too.
    """
    stamps = [
        ride.get("updated_at")
        for ride in rides
        if ride.get("wait") is not None and ride.get("updated_at")
    ]
    if not stamps:
        return fallback
    return float(max(stamps))


def _queue_window(queue: dict, key: str) -> dict | None:
    """A Lightning Lane return window: start, end and the park's state."""
    raw = queue.get(key) or {}
    start = _parse_time(raw.get("returnStart"))
    end = _parse_time(raw.get("returnEnd"))
    state = (raw.get("state") or "").upper()
    if not start and not state:
        return None
    return {"start": start, "end": end, "state": state}


def _rides_from_live(park_key: str, payload: dict) -> list[dict]:
    rides = []
    for item in payload.get("liveData") or []:
        if item.get("entityType") not in ("ATTRACTION", "SHOW"):
            continue
        queue = item.get("queue") or {}
        standby = queue.get("STANDBY") or {}
        wait = standby.get("waitTime")
        if isinstance(wait, bool) or not isinstance(wait, (int, float)):
            wait = None
        status = (item.get("status") or "UNKNOWN").upper()
        rides.append(
            {
                "id": item.get("id"),
                "name": item.get("name") or "Unknown ride",
                "type": item.get("entityType"),
                "park": park_key,
                "status": status,
                "wait": int(wait) if wait is not None else None,
                "single_rider": ((queue.get("SINGLE_RIDER") or {}).get("waitTime")),
                "return_time": _queue_window(queue, "RETURN_TIME"),
                "paid_return": _queue_window(queue, "PAID_RETURN_TIME"),
                "showtimes": item.get("showtimes") or [],
                "forecast": item.get("forecast") or [],
                "updated": item.get("lastUpdated"),
                "updated_at": _epoch(item.get("lastUpdated")),
                "aliases": sorted(aliases_for(item.get("name") or "")),
            }
        )
    rides.sort(key=lambda r: r["name"].lower())
    return rides


def _restaurants_from_live(park_key: str, payload: dict) -> list[dict]:
    """Dining locations in a park. The API posts open or closed, nothing more."""
    spots = []
    for item in payload.get("liveData") or []:
        if item.get("entityType") != "RESTAURANT":
            continue
        spots.append(
            {
                "id": item.get("id"),
                "name": item.get("name") or "Unknown restaurant",
                "park": park_key,
                "status": (item.get("status") or "UNKNOWN").upper(),
                "updated": item.get("lastUpdated"),
                "aliases": sorted(aliases_for(item.get("name") or "")),
            }
        )
    spots.sort(key=lambda s: s["name"].lower())
    return spots


def ride_stats(rides: list[dict]) -> dict:
    """Wait stats for active rides, with an average of the top five waits."""
    open_rides = [r for r in rides if r["status"] == "OPERATING" and r["wait"] is not None]
    waits = sorted(r["wait"] for r in open_rides)
    median = int(round(statistics.median(waits))) if waits else None
    longest = max(open_rides, key=lambda r: r["wait"], default=None)
    shortest = min(open_rides, key=lambda r: r["wait"], default=None)
    top = waits[-5:]
    return {
        "median": median,
        "open_count": len(open_rides),
        "reporting": sum(1 for r in rides if r["wait"] is not None),
        "longest": longest,
        "shortest": shortest,
        "average": int(round(sum(waits) / len(waits))) if waits else None,
        "top_average": int(round(sum(top) / len(top))) if top else None,
    }


async def park_live(park_key: str, refresh: bool = False) -> dict:
    park = PARKS[park_key]
    entry = await _fetch(
        f"live:{park_key}", f"entity/{park['id']}/live", 60, force=refresh
    )
    rides = _rides_from_live(park_key, entry["data"])
    wait_at = wait_time(rides, entry["at"])
    return {
        "key": park_key,
        **park,
        "rides": rides,
        "restaurants": _restaurants_from_live(park_key, entry["data"]),
        "stats": ride_stats(rides),
        "wait_at": wait_at,
        "fetched_at": entry["at"],
        "stale": entry["stale"],
    }


async def world_live(
    keys: list[str] | None = None, refresh: bool = False
) -> dict[str, dict]:
    """Full park views (rides, hours, state and wait age) for a few parks."""
    import asyncio

    keys = keys or MAIN_PARKS
    results = await asyncio.gather(
        *(park_view(k, refresh=refresh) for k in keys), return_exceptions=True
    )
    out: dict[str, dict] = {}
    for key, result in zip(keys, results):
        if isinstance(result, dict):
            out[key] = result
    if not out:
        first = next((r for r in results if isinstance(r, Exception)), None)
        raise DataError(str(first) if first else "No park data")
    return out


async def all_ride_names() -> list[dict]:
    """A best-effort index of every Walt Disney World ride, with its park."""
    try:
        entry = await _fetch("children:dest", f"entity/{DESTINATION}/children", 86400)
        children = entry["data"].get("children") or []
    except DataError:
        return []
    park_names = {p["id"]: key for key, p in PARKS.items()}
    rides: dict[str, dict] = {}
    for child in children:
        kind = child.get("entityType")
        if kind not in ("ATTRACTION", "SHOW"):
            continue
        parent = child.get("parentId") or ""
        park_key = park_names.get(parent)
        if not park_key:
            continue
        rides[child["id"]] = {
            "id": child["id"],
            "name": child.get("name") or "",
            "type": kind,
            "park": park_key,
            "aliases": sorted(aliases_for(child.get("name") or "")),
        }
    return list(rides.values())


# ---------------------------------------------------------------- schedule


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(ET)


async def park_schedule(park_key: str) -> list[dict]:
    park = PARKS[park_key]
    entry = await _fetch(f"schedule:{park_key}", f"entity/{park['id']}/schedule", 900)
    return entry["data"].get("schedule") or []


def day_info(schedule: list[dict], day: date | None = None) -> dict | None:
    """Opening hours for one park-local day, with early entry when it exists."""
    day = day or datetime.now(ET).date()
    iso = day.isoformat()
    rows = [r for r in schedule if r.get("date") == iso]
    operating = [r for r in rows if r.get("type") == "OPERATING"]
    early = [
        r
        for r in rows
        if r.get("type") == "TICKETED_EVENT"
        and "early" in (r.get("description") or "").lower()
    ]
    events = [
        r
        for r in rows
        if r.get("type") not in ("OPERATING", "TICKETED_EVENT")
        and r.get("description")
    ]
    opens = _parse_time(operating[0].get("openingTime")) if operating else None
    closes = _parse_time(operating[0].get("closingTime")) if operating else None
    if not operating:
        # The next open day needs an OPERATING row, not a party or event row.
        upcoming = sorted(
            r.get("date")
            for r in schedule
            if r.get("type") == "OPERATING" and r.get("date", "") > iso
        )
        return {
            "date": iso,
            "closed": True,
            "opens": None,
            "closes": None,
            "early": _parse_time(early[0].get("openingTime")) if early else None,
            "events": [e.get("description") for e in events],
            "next_open_date": upcoming[0] if upcoming else None,
        }
    return {
        "date": iso,
        "closed": False,
        "opens": opens,
        "closes": closes,
        "early": _parse_time(early[0].get("openingTime")) if early else None,
        "extended": [
            e.get("description") for e in events if "extended" in (e.get("description") or "").lower()
        ],
        "events": [e.get("description") for e in events if e.get("description")],
        "next_open_date": iso,
    }


# A park with this many fresh, operating rides is open, even when the day
# schedule says it closed. Party nights do this.
LIVE_RIDES_FOR_OPEN = 3
LIVE_OPEN_WINDOW = 2 * 60 * 60


def park_state(
    info: dict | None,
    now: datetime | None = None,
    live: dict | None = None,
) -> dict:
    """One state for a park: posted hours first, live rides when hours are missing."""
    now = now or datetime.now(ET)
    live = live or {}
    rides = live.get("rides") or []
    posting = [
        r for r in rides
        if (r.get("status") or "").upper() == "OPERATING" and r.get("wait") is not None
    ]
    wait_at = live.get("wait_at")
    running = bool(
        len(posting) >= LIVE_RIDES_FOR_OPEN
        and not live.get("stale")
        and wait_at
        and now.timestamp() - wait_at <= LIVE_OPEN_WINDOW
    )
    if info and not info.get("closed"):
        opens, closes = info.get("opens"), info.get("closes")
        # Posted closing time wins, so a closed park never says "Open now".
        if closes and now >= closes:
            return {"state": "closed", "label": "Closed for today", "detail": f"Closed at {clock(closes)}"}
        if opens and (running or now >= opens):
            detail = f"until {clock(closes)}" if closes else ""
            return {"state": "open", "label": "Open now", "detail": detail}
        if opens and closes:
            minutes = int((opens - now).total_seconds() // 60)
            if minutes <= 90:
                label = f"Opens in {minutes} min"
            else:
                label = "Opens " + opens.strftime("%-I:%M %p")
            return {"state": "before", "label": label, "detail": f"{clock(opens)}–{clock(closes)}"}
    if info and info.get("closed"):
        return {"state": "closed", "label": "Closed today", "detail": ""}
    if running:
        return {"state": "open", "label": "Open now", "detail": "hours not posted"}
    return {"state": "unknown", "label": "Hours not posted", "detail": ""}


async def park_view(key: str, refresh: bool = False) -> dict:
    """One park, one shape: rides, restaurants, hours, state and wait age."""
    live = await park_live(key, refresh=refresh)
    info = tomorrow = None
    try:
        schedule = await park_schedule(key)
        info = day_info(schedule)
        tomorrow = day_info(schedule, datetime.now(ET).date() + timedelta(days=1))
    except DataError:
        pass
    live["info"] = info
    live["tomorrow"] = tomorrow
    state = park_state(info, live=live)
    live["state"] = state
    note_status(key, live["wait_at"], live["stale"], open_now=_state_active(state))
    return live


def clock(dt: datetime | None) -> str:
    if not dt:
        return "--"
    return dt.strftime("%-I:%M %p")


def show_schedule(ride: dict) -> dict | None:
    """Show times for today, or for the latest day that has times.

    Long "Operating" rows are meet-and-greet windows, not single shows, so they
    get flagged. ThemeParks.wiki dates every show time in park-local time.
    """
    entries = []
    for row in ride.get("showtimes") or []:
        start = _parse_time(row.get("startTime"))
        if not start:
            continue
        end = _parse_time(row.get("endTime"))
        kind = (row.get("type") or "").lower()
        window = bool(end and kind == "operating" and end - start > timedelta(hours=2))
        entries.append({"start": start, "end": end, "window": window})
    if not entries:
        return None
    by_day: dict[date, list[dict]] = {}
    for entry in entries:
        by_day.setdefault(entry["start"].date(), []).append(entry)
    today = datetime.now(ET).date()
    day = today if today in by_day else max(by_day)
    return {
        "date": day,
        "is_today": day == today,
        "times": sorted(by_day[day], key=lambda e: e["start"]),
    }


def minutes_label(value: float | None, suffix: str = "min") -> str:
    if value is None:
        return "--"
    return f"{int(round(value))} {suffix}"


# ---------------------------------------------------------------- history


def _history_rows(payload: dict) -> list[dict]:
    for key in ("data", "history", "rows", "changes"):
        rows = payload.get(key)
        if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "time" in rows[0]:
            return rows
    for value in payload.values():
        if isinstance(value, list) and value and isinstance(value[0], dict) and "time" in value[0]:
            return value
    return []


def forecast_profile(ride: dict) -> dict | None:
    """The park's own hourly forecast for today, shaped like a history profile."""
    today = datetime.now(ET).date()
    hours: dict[int, int] = {}
    points = 0
    for point in ride.get("forecast") or []:
        stamp = _parse_time(point.get("time"))
        wait = point.get("waitTime")
        if not stamp or stamp.date() != today:
            continue
        if not isinstance(wait, (int, float)) or isinstance(wait, bool):
            continue
        hours[stamp.hour] = int(round(wait))
        points += 1
    if len(hours) < 3:
        return None
    return {
        "hours": hours,
        "samples": points,
        "dates": [today.isoformat()],
        "ride_id": ride.get("id"),
        "park": ride.get("park"),
        "source": "forecast",
    }


async def hourly_profile(ride_id: str, park_key: str, days: int = 6) -> dict | None:
    """Median standby wait by park-local hour, from the last `days` days."""
    cached = _cache.get(f"profile:{ride_id}")
    if cached and cached["exp"] > time.time():
        return cached["data"]

    import asyncio

    today = datetime.now(ET).date()
    wanted = [today - timedelta(days=i) for i in range(2, days + 2)]

    async def one(day: date):
        try:
            entry = await _fetch(
                f"history:{ride_id}:{day.isoformat()}",
                f"entity/{ride_id}/history?date={day.isoformat()}",
                86400 * 7,
            )
            return day, _history_rows(entry["data"])
        except DataError:
            return day, []

    results = await asyncio.gather(*(one(d) for d in wanted))
    buckets: dict[int, list[int]] = {h: [] for h in range(24)}
    used_dates: list[str] = []
    for day, rows in results:
        found = False
        for row in rows:
            if (row.get("status") or "").upper() != "OPERATING":
                continue
            wait = ((row.get("queue") or {}).get("STANDBY") or {}).get("waitTime")
            stamp = _parse_time(row.get("time"))
            if not isinstance(wait, (int, float)) or isinstance(wait, bool) or not stamp:
                continue
            if stamp.date() != day:
                continue
            buckets[stamp.hour].append(int(wait))
            found = True
        if found:
            used_dates.append(day.isoformat())

    hours = {h: int(round(statistics.median(v))) for h, v in buckets.items() if len(v) >= 3}
    if len(hours) < 3:
        return None
    profile = {
        "hours": hours,
        "samples": sum(len(v) for v in buckets.values()),
        "dates": sorted(used_dates),
        "ride_id": ride_id,
        "park": park_key,
    }
    _cache[f"profile:{ride_id}"] = {"data": profile, "at": time.time(), "exp": time.time() + 21600, "stale": False}
    return profile


def typical_wait(profile: dict | None, when: datetime) -> int | None:
    if not profile:
        return None
    return profile["hours"].get(when.hour)


def best_window(
    profile: dict | None,
    info: dict | None,
    now: datetime | None = None,
    allow_past: bool = False,
) -> dict | None:
    """Lowest typical two-hour window in the park day."""
    now = now or datetime.now(ET)
    if not profile or not info or info.get("closed") or not info.get("opens") or not info.get("closes"):
        return None
    opens, closes = info["opens"], info["closes"]
    candidates = []
    for hour in range(opens.hour, 24):
        values = [profile["hours"].get(hour), profile["hours"].get(hour + 1)]
        values = [v for v in values if v is not None]
        if not values:
            continue
        start = opens.replace(hour=hour, minute=0, second=0, microsecond=0)
        end = start + timedelta(hours=2)
        # A quiet window must fit inside the posted day, including a midnight close.
        if end > closes:
            continue
        if not allow_past and end <= now + timedelta(minutes=20):
            continue
        candidates.append({"hour": hour, "value": int(round(sum(values) / len(values)))})
    if not candidates:
        return None
    best = min(candidates, key=lambda c: c["value"])
    start = opens.replace(hour=best["hour"], minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=2)
    return {
        "start": start,
        "end": end,
        "value": best["value"],
        "label": f"{start.strftime('%-I %p')}–{end.strftime('%-I %p')}",
        "is_now": start <= now < end,
    }
