"""Optional AI fallback for questions the Python rules cannot match.

The rules always run first. Only when they find no match does Mickey ask
an AI service to turn the guest's words into a small JSON parse. That parse
becomes a plain question the rules already know how to answer, so every
answer card, number and check still comes from answers.py. No API key means
this module does nothing.

AI services, in order:
- OpenRouter, when OPENROUTER_API_KEY is set (first choice).
- Google Gemini, when GEMINI_API_KEY is set (fallback).
- Groq, when GROQ_API_KEY is set (last choice).

If one service fails or gives no usable reply, the next one is tried.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import OrderedDict
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from threading import Lock

import httpx

from data import ET, name_key

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# Free model that lists structured outputs. Change it with OPENROUTER_MODEL.
OPENROUTER_DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl:free"
OPENROUTER_MAX_TOKENS = 2048
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-20b"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Gemini 2.5 models are closed to projects that never used them. New keys
# must use 3.5 Flash-Lite, which has a free tier and JSON schema output.
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash-lite"
TIMEOUT = httpx.Timeout(8.0, connect=3.0)

# Warnings go to stderr, so Render shows them in the service logs.
logger = logging.getLogger("mickey.ai")


def _clip(text: str, limit: int = 300) -> str:
    """One short line for a log message."""
    return " ".join(str(text or "").split())[:limit]


# ---------------------------------------------------------------- cache

# Every good AI phrase is kept for a while, so the same question does not use
# the free quota twice. Keys include the service, the model and the facts.
CACHE_TTL = 6 * 3600
CACHE_MAX = 256
_CACHE: "OrderedDict[tuple, tuple[float, object]]" = OrderedDict()
_CACHE_LOCK = Lock()
_MISS = object()
# The service that answered the latest AI call in this task (one request).
_LAST_USED: ContextVar[dict | None] = ContextVar("mickey_ai_used", default=None)


def clear_cache() -> None:
    """Drop every cached AI phrase."""
    with _CACHE_LOCK:
        _CACHE.clear()


def _cache_get(key: tuple):
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return _MISS
        expires, value = hit
        if expires <= now:
            _CACHE.pop(key, None)
            return _MISS
        _CACHE.move_to_end(key)
        return value


def _cache_set(key: tuple, value, used: dict) -> None:
    now = time.monotonic()
    with _CACHE_LOCK:
        _CACHE[key] = (now + CACHE_TTL, (value, used))
        _CACHE.move_to_end(key)
        while len(_CACHE) > CACHE_MAX:
            _CACHE.popitem(last=False)


def _cache_lookup(key: tuple):
    """Cached value for this key, or _MISS. Also records who answered."""
    hit = _cache_get(key)
    if hit is _MISS:
        return _MISS
    value, used = hit
    _LAST_USED.set(used)
    return value


def _cache_store(key: tuple, value, used: dict) -> None:
    """Cache a value with the service that answered and record it."""
    _cache_set(key, value, used)
    _LAST_USED.set(used)


def _text_key(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _lines_key(lines: list[str]) -> str:
    return "\n".join(lines)


def _key(kind: str, *parts) -> tuple:
    used = model_used()
    return (kind, used.get("provider", ""), used.get("model", ""), *parts)


def _pick_names(raw, allowed: list[str], limit: int) -> list[str]:
    """Real names from the allowed list, in the AI's order, without duplicates."""
    by_key = {name_key(name): name for name in allowed}
    picked: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, str):
            continue
        found = by_key.get(name_key(item))
        if found and found not in picked:
            picked.append(found)
    return picked[:limit]


def _catalog_sig(catalog: dict) -> tuple:
    names = sorted(
        name_key(item.get("name") or "")
        for item in catalog.get("rides") or []
        if isinstance(item, dict) and item.get("name")
    )
    parks = sorted(
        str(item.get("key") or "")
        for item in catalog.get("parks") or []
        if isinstance(item, dict) and item.get("key")
    )
    return (tuple(names), tuple(parks))


INTENTS = (
    "ride_wait",
    "ride_best",
    "compare_rides",
    "park_busy",
    "longest",
    "next",
    "shortest_ride",
    "show",
    "shows",
    "closed",
    "restaurants",
    "lightning",
    "hours",
    "compare_parks",
    "plan",
    "recap",
    "none",
)
PARK_KEYS = ("mk", "epcot", "hs", "ak", "tl", "bb")

SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": list(INTENTS),
            "description": "What the guest is asking for. Use none if no intent fits.",
        },
        "rides": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Exact attraction or show names from the list. One for a single focus, "
                "2 or 3 for compare_rides. Empty when no attraction or show is named."
            ),
        },
        "parks": {
            "type": "array",
            "items": {"type": "string", "enum": list(PARK_KEYS)},
            "description": "Park keys named or clearly implied. Empty when no park is mentioned.",
        },
        "day": {
            "type": "string",
            "description": "today, tomorrow, an ISO date YYYY-MM-DD, or none.",
        },
        "show_kind": {
            "type": "string",
            "enum": ["parade", "fireworks", "none"],
        },
    },
    "required": ["intent", "rides", "parks", "day", "show_kind"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You sort one guest question about Walt Disney World into a small JSON object for a rule-based assistant. Do not answer the question.

Intents:
- ride_wait: current wait, status, or "is X closed/down" for ONE attraction or show
- ride_best: best time to ride or visit a named attraction, or a wait question for a future day
- compare_rides: compare wait times for 2 or 3 attractions
- park_busy: how busy one park is, or which park is busiest
- longest: longest waits overall or in one park
- next: what to ride next, or shortest lines in a park
- shortest_ride: the shortest wait among all rides
- show: showtime for one named show or night show
- shows: list shows, parades, or fireworks, optionally in one park
- closed: which rides are down or closed, optionally in one park
- restaurants: which restaurants are open or where to eat, optionally in one park
- lightning: Lightning Lane or skip-the-line options, optionally for one ride or park
- hours: park opening or closing hours, optionally for one park and one day
- compare_parks: compare two or more parks
- plan: a plan or order of rides for a park day, often with kids, a time limit or "what should we do first"
- recap: a recap or summary of today, or how the parks look overall right now
- none: none of the above, or the question is unclear

Rules:
- Use exact attraction or show names from the list. Never invent names.
- Put one focus attraction or show in "rides". For compare_rides put 2 or 3 attractions in the order asked.
- Put park keys in "parks" for shows, closed, restaurants, longest, next, hours, lightning, park_busy, plan and recap. Use [] when no park is named.
- Use "ride_wait" when the guest asks about one ride's status, even if they say closed or down.
- For "day", use "today", "tomorrow", an ISO date YYYY-MM-DD when the guest names a date, or "none".
- For "show_kind", use "parade", "fireworks", or "none".
- A loose description can still point to one ride: "space coaster" means Space Mountain. Pick the best fit from the list instead of none.
- Use "plan" when the guest asks what to do with their day, even without the word plan.
- Use "recap" for a summary of the day, not for one ride or one park's waits.
- Use "none", or leave "rides" empty, only when nothing in the list fits the ride or show.
"""

RANK_SCHEMA = {
    "type": "object",
    "properties": {
        "ranked": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The same ride names, most likely first. Use exact names from the list.",
        },
    },
    "required": ["ranked"],
    "additionalProperties": False,
}

RANK_PROMPT = """You help a Walt Disney World app pick buttons for an unclear ride question. You get one guest question and a short list of possible rides. Order the rides from most likely to least likely to be what the guest means. Use only the exact ride names in the list. Do not add names. Do not answer the question. Return JSON only."""

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "stops": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Up to 6 exact stop names from the available list, in visit order.",
        },
    },
    "required": ["stops"],
    "additionalProperties": False,
}

PLAN_PROMPT = """You make a short visit plan for one day at a Walt Disney World park for a rule-based assistant. Use only the stops and facts in the list. Do not add stops, numbers, times or facts that are not in the list.

Rules:
- Pick up to 6 stops and put them in the best order for the guest's request.
- Start with a good first stop for the time of day and the waits shown.
- Use exact stop names from the available list. Never invent names.
- Skip stops marked down. Pick fewer stops when the guest has little time.
- If the guest gives an end time, pick stops that fit before it.
- Return JSON only."""

RECAP_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {"type": "string"},
            "description": "3 to 5 short sentences for the recap, one sentence per item.",
        },
    },
    "required": ["lines"],
    "additionalProperties": False,
}

RECAP_PROMPT = """You write a short recap of the day for a Walt Disney World park app. Use only the facts in the list. Do not add rides, numbers, times or facts that are not in the list. Write 3 to 5 short sentences in simple English, one sentence per item. No bullet points, no markdown, no emoji. If the facts list one park, start with that park and its waits. If they list more than one park, start with the busiest park and its waits. Then mention the longest lines, rides that are down, and any fireworks or hours in the facts. If a fact is missing, leave it out. Return JSON only."""


def openrouter_key() -> str:
    return (os.environ.get("OPENROUTER_API_KEY") or "").strip()


def groq_key() -> str:
    return (os.environ.get("GROQ_API_KEY") or "").strip()


def gemini_key() -> str:
    return (os.environ.get("GEMINI_API_KEY") or "").strip()


def provider_order() -> list[str]:
    """AI services with a key set, in the order they are tried."""
    order: list[str] = []
    if openrouter_key():
        order.append("openrouter")
    if gemini_key():
        order.append("gemini")
    if groq_key():
        order.append("groq")
    return order


def provider() -> str:
    """First AI service to call, or "" when no key is set."""
    order = provider_order()
    return order[0] if order else ""


def enabled() -> bool:
    """True when an OpenRouter, Gemini or Groq key is set. Rules work without one."""
    return bool(provider())


def openrouter_model() -> str:
    value = (os.environ.get("OPENROUTER_MODEL") or OPENROUTER_DEFAULT_MODEL).strip()
    return value or OPENROUTER_DEFAULT_MODEL


def groq_model() -> str:
    return (os.environ.get("GROQ_MODEL") or GROQ_DEFAULT_MODEL).strip() or GROQ_DEFAULT_MODEL


def gemini_model() -> str:
    value = (os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL).strip()
    return value or GEMINI_DEFAULT_MODEL


def _model_for(which: str) -> dict:
    if which == "openrouter":
        return {"provider": "openrouter", "model": openrouter_model()}
    if which == "groq":
        return {"provider": "groq", "model": groq_model()}
    if which == "gemini":
        return {"provider": "gemini", "model": gemini_model()}
    return {}


def model_used() -> dict:
    """The first-choice AI service and model, or {} when no key is set."""
    return _model_for(provider())


def last_used() -> dict:
    """The service and model that answered the latest call in this task."""
    return _LAST_USED.get() or model_used()


def _prompt(message: str, context: dict, catalog: dict) -> tuple[str, str]:
    """The system prompt and the user text sent to the AI service."""
    park_names = {
        entry["key"]: entry.get("name") or entry["key"]
        for entry in catalog.get("parks") or []
        if isinstance(entry, dict) and entry.get("key")
    }
    grouped: dict[str, list[str]] = {key: [] for key in park_names}
    for item in catalog.get("rides") or []:
        name = (item.get("name") or "").strip()
        park = item.get("park")
        if not name or park not in grouped:
            continue
        kind = "show" if (item.get("type") or "").upper() == "SHOW" else "ride"
        grouped[park].append(f"{name} ({kind})")

    lines = [
        f"{park_names[key]} [{key}]: " + "; ".join(names)
        for key, names in grouped.items()
        if names
    ]
    today = datetime.now(ET).date()
    focus = []
    if context.get("ride_name"):
        focus.append(f"last ride in focus: {context['ride_name']}")
    if context.get("park"):
        focus.append(f"last park in focus: {context['park']}")

    user = f"Today is {today.isoformat()} ({today.strftime('%A')}).\n"
    if focus:
        user += "Conversation focus: " + "; ".join(focus) + ".\n"
    user += "Allowed attractions and shows by park:\n" + "\n".join(lines)
    user += f"\n\nGuest question: {message}\nReturn JSON only."
    return SYSTEM_PROMPT, user


def _chat_payload(
    system: str,
    user: str,
    schema: dict,
    model: str,
    *,
    token_field: str = "max_completion_tokens",
    max_tokens: int = 1024,
) -> dict:
    """An OpenAI-style chat completion request with one strict JSON schema."""
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "mickey_parse",
                "strict": True,
                "schema": schema,
            },
        },
        "temperature": 0,
        token_field: max_tokens,
    }


def _openrouter_chat(system: str, user: str, schema: dict) -> dict:
    """An OpenRouter chat completion request with one strict JSON schema."""
    return _chat_payload(
        system,
        user,
        schema,
        openrouter_model(),
        token_field="max_tokens",
        max_tokens=OPENROUTER_MAX_TOKENS,
    )


def _gemini_payload(system: str, user: str, schema: dict) -> dict:
    """A Gemini generateContent request with one JSON schema."""
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        # No temperature: 3.5 Flash-Lite and later models ignore it.
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            "maxOutputTokens": 1024,
        },
    }


def _build_payload(message: str, context: dict, catalog: dict) -> dict:
    """The request body for Groq's chat completions endpoint."""
    system, user = _prompt(message, context, catalog)
    return _chat_payload(system, user, SCHEMA, groq_model())


def _build_openrouter_payload(message: str, context: dict, catalog: dict) -> dict:
    """The request body for OpenRouter's chat completions endpoint."""
    system, user = _prompt(message, context, catalog)
    return _openrouter_chat(system, user, SCHEMA)


def _build_gemini_payload(message: str, context: dict, catalog: dict) -> dict:
    """The request body for Gemini's generateContent endpoint."""
    system, user = _prompt(message, context, catalog)
    return _gemini_payload(system, user, SCHEMA)


def _day_phrase(value, today: date) -> str:
    """Turn a parsed day into words the rule parser understands."""
    if not isinstance(value, str):
        return ""
    raw = value.strip().lower()
    if raw in ("", "none", "today"):
        return ""
    if raw == "tomorrow":
        return " tomorrow"
    if raw == "day after tomorrow":
        found = today + timedelta(days=2)
        return f" on {found.strftime('%b')} {found.day}"
    try:
        found = date.fromisoformat(raw)
    except ValueError:
        return ""
    delta = (found - today).days
    # The rule parser picks the next matching month and day. Keep it within
    # half a year so a date in a later year cannot land on the wrong year.
    if delta <= 0 or delta > 180:
        return ""
    return f" on {found.strftime('%b')} {found.day}"


def question_from_parse(parsed: dict, catalog: dict, today: date | None = None) -> str | None:
    """A plain question for the rules, or None when the parse is not usable."""
    if not isinstance(parsed, dict):
        return None
    intent = parsed.get("intent")
    if intent not in INTENTS or intent == "none":
        return None
    today = today or datetime.now(ET).date()

    by_name: dict[str, dict] = {}
    for item in catalog.get("rides") or []:
        if isinstance(item, dict) and item.get("name"):
            by_name.setdefault(name_key(item["name"]), item)

    picked: list[dict] = []
    seen: set[str] = set()
    raw_rides = parsed.get("rides")
    for raw in raw_rides if isinstance(raw_rides, list) else []:
        if not isinstance(raw, str):
            continue
        item = by_name.get(name_key(raw))
        if not item:
            continue
        key = name_key(item["name"])
        if key in seen:
            continue
        seen.add(key)
        picked.append(item)

    parks = {
        entry["key"]: entry.get("name") or entry["key"]
        for entry in catalog.get("parks") or []
        if isinstance(entry, dict) and entry.get("key")
    }
    keys: list[str] = []
    raw_parks = parsed.get("parks")
    for raw in raw_parks if isinstance(raw_parks, list) else []:
        key = raw.strip().lower() if isinstance(raw, str) else ""
        if key in parks and key not in keys:
            keys.append(key)

    day = _day_phrase(parsed.get("day"), today)
    kind = parsed.get("show_kind")
    if kind not in ("parade", "fireworks", "none"):
        kind = "none"

    if intent == "ride_wait":
        if not picked:
            return None
        ride = picked[0]
        if (ride.get("type") or "").upper() == "SHOW":
            return f"What time is {ride['name']}?"
        return f"How long is the wait for {ride['name']}{day}?"

    if intent == "ride_best":
        if not picked:
            return None
        return f"Best time for {picked[0]['name']}{day}?"

    if intent == "compare_rides":
        rides = [r for r in picked if (r.get("type") or "").upper() != "SHOW"][:3]
        if len(rides) < 2:
            return None
        return "Compare " + " and ".join(r["name"] for r in rides) + "?"

    if intent == "park_busy":
        if len(keys) >= 2:
            return f"Compare {parks[keys[0]]} and {parks[keys[1]]}?"
        if keys:
            return f"How busy is {parks[keys[0]]}?"
        return "Which park is busiest?"

    if intent == "compare_parks":
        if len(keys) >= 2:
            return f"Compare {parks[keys[0]]} and {parks[keys[1]]}?"
        if keys:
            return f"How busy is {parks[keys[0]]}?"
        return None

    if intent == "longest":
        if keys:
            return f"What are the longest waits at {parks[keys[0]]}?"
        return "Longest waits right now"

    if intent == "next":
        if keys:
            return f"What should I ride next at {parks[keys[0]]}?"
        return "What should I ride next?"

    if intent == "shortest_ride":
        return "Which ride has the shortest wait?"

    if intent == "show":
        if not picked or (picked[0].get("type") or "").upper() != "SHOW":
            return None
        return f"What time is {picked[0]['name']}?"

    if intent == "shows":
        subject = "parades" if kind == "parade" else "fireworks" if kind == "fireworks" else "shows"
        if keys:
            return f"What {subject} are at {parks[keys[0]]}?"
        return f"What {subject} are there?"

    if intent == "closed":
        if keys:
            return f"What's closed at {parks[keys[0]]}?"
        return "What's closed right now?"

    if intent == "restaurants":
        if keys:
            return f"What restaurants are at {parks[keys[0]]}?"
        return "What restaurants are open?"

    if intent == "lightning":
        if picked:
            return f"Lightning Lane for {picked[0]['name']}?"
        if keys:
            return f"Lightning Lane at {parks[keys[0]]}?"
        return "How does Lightning Lane work?"

    if intent == "hours":
        if len(keys) == 1:
            return f"What are the hours for {parks[keys[0]]}{day}?"
        return f"What are the park hours{day}?"

    if intent == "plan":
        if keys:
            return f"Make a day plan for {parks[keys[0]]}?"
        return "Make a day plan"

    if intent == "recap":
        if keys:
            return f"How does today look at {parks[keys[0]]}?"
        return "How does today look?"

    return None


async def _ask_chat(service: str, url: str, key: str, model: str, payload: dict) -> str | None:
    """Send one OpenAI-style chat completion request and return the reply text."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                url,
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        if response.status_code != 200:
            logger.warning(
                "%s %s reply %s: %s",
                service,
                model,
                response.status_code,
                _clip(getattr(response, "text", "")),
            )
            return None
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            logger.warning("%s %s gave no text", service, model)
            return None
        return content
    except Exception as exc:
        logger.warning("%s request failed: %s: %s", service, type(exc).__name__, _clip(str(exc)))
        return None


async def _ask_openrouter(payload: dict) -> str | None:
    """Send one OpenRouter chat completion request and return the reply text."""
    return await _ask_chat(
        "OpenRouter", OPENROUTER_URL, openrouter_key(), openrouter_model(), payload
    )


async def _ask_groq(payload: dict) -> str | None:
    """Send one Groq chat completion request and return the reply text."""
    return await _ask_chat("Groq", GROQ_URL, groq_key(), groq_model(), payload)


async def _ask_gemini(payload: dict) -> str | None:
    """Send one Gemini generateContent request and return the reply text."""
    try:
        url = GEMINI_URL.format(model=gemini_model())
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                url,
                headers={
                    "x-goog-api-key": gemini_key(),
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        if response.status_code != 200:
            logger.warning(
                "Gemini %s reply %s: %s",
                gemini_model(),
                response.status_code,
                _clip(getattr(response, "text", "")),
            )
            return None
        data = response.json()
        candidates = data.get("candidates") or []
        parts = candidates[0]["content"]["parts"] if candidates else []
        text = "".join(
            part.get("text", "")
            for part in parts
            if isinstance(part, dict) and not part.get("thought")
        )
        if not text.strip():
            logger.warning(
                "Gemini %s gave no text: %s",
                gemini_model(),
                _clip(response.text),
            )
            return None
        return text
    except Exception as exc:
        logger.warning("Gemini request failed: %s: %s", type(exc).__name__, _clip(str(exc)))
        return None


def _parse_json(content: str):
    """Read a JSON object, also when the model wrapped it in code fences."""
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return json.loads(text)


async def _ask_json(system: str, user: str, schema: dict) -> tuple[str, dict, dict] | None:
    """Try each service in order and return (raw, data, used) for the first good reply."""
    for which in provider_order():
        if which == "openrouter":
            content = await _ask_openrouter(_openrouter_chat(system, user, schema))
        elif which == "gemini":
            content = await _ask_gemini(_gemini_payload(system, user, schema))
        else:
            content = await _ask_groq(_chat_payload(system, user, schema, groq_model()))
        if not content:
            continue
        try:
            parsed = _parse_json(content)
        except Exception:
            logger.warning("%s reply was not JSON: %s", which, _clip(content))
            continue
        if not isinstance(parsed, dict):
            logger.warning("%s reply was not a JSON object: %s", which, _clip(content))
            continue
        return content, parsed, _model_for(which)
    return None


async def parse_question(
    message: str,
    context: dict,
    catalog: dict,
    today: date | None = None,
) -> str | None:
    """Ask the AI service to sort an unmatched question into a rule-shaped question."""
    which = provider()
    if not which:
        return None
    today = today or datetime.now(ET).date()
    context = context or {}
    key = _key(
        "parse",
        today.isoformat(),
        _text_key(message),
        context.get("park") or "",
        context.get("ride_name") or "",
        _catalog_sig(catalog),
    )
    cached = _cache_lookup(key)
    if cached is not _MISS:
        return cached
    system, user = _prompt(message, context, catalog)
    reply = await _ask_json(system, user, SCHEMA)
    if not reply:
        return None
    content, parsed, used = reply
    question = question_from_parse(parsed, catalog, today=today)
    if not question:
        logger.warning("%s parse gave no usable question: %s", which, _clip(content))
        return None
    _cache_store(key, question, used)
    return question


async def rank_candidates(message: str, context: dict, names: list[str]) -> list[str] | None:
    """Order unsure ride buttons from most likely to least likely.

    Only exact names from the given list are kept, in the list's own spelling.
    """
    which = provider()
    cleaned: list[str] = []
    for name in names or []:
        if isinstance(name, str) and name.strip() and name.strip() not in cleaned:
            cleaned.append(name.strip())
    if not which or len(cleaned) < 2:
        return None
    context = context or {}
    key = _key(
        "rank",
        _text_key(message),
        context.get("park") or "",
        context.get("ride_name") or "",
        tuple(cleaned),
    )
    cached = _cache_lookup(key)
    if cached is not _MISS:
        return cached
    user = (
        "Guest question: " + str(message or "").strip()
        + "\nPossible rides:\n" + "\n".join(f"- {name}" for name in cleaned)
        + "\nReturn JSON only."
    )
    reply = await _ask_json(RANK_PROMPT, user, RANK_SCHEMA)
    if not reply:
        return None
    content, parsed, used = reply
    ranked = _pick_names(parsed.get("ranked"), cleaned, len(cleaned))
    if not ranked:
        logger.warning("%s rank gave no usable ride: %s", which, _clip(content))
        return None
    # Keep every button, with the AI order first.
    for name in cleaned:
        if name not in ranked:
            ranked.append(name)
    ranked = ranked[:3]
    _cache_store(key, ranked, used)
    return ranked


MAX_PLAN_STOPS = 6


async def plan_day(message: str, facts: list[str], names: list[str]) -> list[str] | None:
    """Order up to 6 real stops for the day from the rule-built facts."""
    which = provider()
    if not which:
        return None
    allowed = [name for name in (names or []) if isinstance(name, str) and name.strip()]
    clean_facts = [str(line) for line in (facts or []) if str(line).strip()]
    if not allowed or not clean_facts:
        return None
    key = _key("plan", _text_key(message), _lines_key(clean_facts), tuple(allowed))
    cached = _cache_lookup(key)
    if cached is not _MISS:
        return cached
    user = (
        "Guest request: " + str(message or "").strip()
        + "\nFacts:\n" + "\n".join(f"- {line}" for line in clean_facts)
        + "\n\nAllowed stop names (exact spelling):\n"
        + "\n".join(f"- {name}" for name in allowed)
        + "\nReturn JSON only."
    )
    reply = await _ask_json(PLAN_PROMPT, user, PLAN_SCHEMA)
    if not reply:
        return None
    content, parsed, used = reply
    stops = _pick_names(parsed.get("stops"), allowed, MAX_PLAN_STOPS)
    if not stops:
        logger.warning("%s plan gave no usable stops: %s", which, _clip(content))
        return None
    _cache_store(key, stops, used)
    return stops


MAX_RECAP_LINES = 5


async def write_recap(message: str, facts: list[str]) -> list[str] | None:
    """Write 3 to 5 short recap sentences from the rule-built facts."""
    which = provider()
    if not which:
        return None
    clean_facts = [str(line) for line in (facts or []) if str(line).strip()]
    if not clean_facts:
        return None
    key = _key("recap", _lines_key(clean_facts))
    cached = _cache_lookup(key)
    if cached is not _MISS:
        return cached
    user = (
        "Guest question: " + str(message or "").strip()
        + "\nFacts:\n" + "\n".join(f"- {line}" for line in clean_facts)
        + "\nReturn JSON only."
    )
    reply = await _ask_json(RECAP_PROMPT, user, RECAP_SCHEMA)
    if not reply:
        return None
    content, parsed, used = reply
    lines: list[str] = []
    raw = parsed.get("lines")
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, str):
            continue
        line = " ".join(item.split())
        if line:
            lines.append(line[:240])
    if not lines:
        logger.warning("%s recap gave no usable lines: %s", which, _clip(content))
        return None
    lines = lines[:MAX_RECAP_LINES]
    _cache_store(key, lines, used)
    return lines
