"""Optional AI fallback for questions the Python rules cannot match.

The rules always run first. Only when they find no match does Mickey ask
an AI service to turn the guest's words into a small JSON parse. That parse
becomes a plain question the rules already know how to answer, so every
answer card, number and check still comes from answers.py. No API key means
this module does nothing.

Two services are supported:
- Groq, when GROQ_API_KEY is set (first choice).
- Google Gemini, when GEMINI_API_KEY is set and GROQ_API_KEY is not.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta

import httpx

from data import ET, name_key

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
- none: none of the above, or the question is unclear

Rules:
- Use exact attraction or show names from the list. Never invent names.
- Put one focus attraction or show in "rides". For compare_rides put 2 or 3 attractions in the order asked.
- Put park keys in "parks" for shows, closed, restaurants, longest, next, hours, lightning and park_busy. Use [] when no park is named.
- Use "ride_wait" when the guest asks about one ride's status, even if they say closed or down.
- For "day", use "today", "tomorrow", an ISO date YYYY-MM-DD when the guest names a date, or "none".
- For "show_kind", use "parade", "fireworks", or "none".
- A loose description can still point to one ride: "space coaster" means Space Mountain. Pick the best fit from the list instead of none.
- Use "none", or leave "rides" empty, only when nothing in the list fits the ride or show.
"""


def groq_key() -> str:
    return (os.environ.get("GROQ_API_KEY") or "").strip()


def gemini_key() -> str:
    return (os.environ.get("GEMINI_API_KEY") or "").strip()


def provider() -> str:
    """Which AI service to call: "groq", "gemini", or "" when no key is set."""
    if groq_key():
        return "groq"
    if gemini_key():
        return "gemini"
    return ""


def enabled() -> bool:
    """True when a Groq or Gemini API key is set. The rules work without one."""
    return bool(provider())


def groq_model() -> str:
    return (os.environ.get("GROQ_MODEL") or GROQ_DEFAULT_MODEL).strip() or GROQ_DEFAULT_MODEL


def gemini_model() -> str:
    value = (os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL).strip()
    return value or GEMINI_DEFAULT_MODEL


def model_used() -> dict:
    """The AI service and model to name on a reply, or {} when no key is set."""
    which = provider()
    if which == "groq":
        return {"provider": "groq", "model": groq_model()}
    if which == "gemini":
        return {"provider": "gemini", "model": gemini_model()}
    return {}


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


def _build_payload(message: str, context: dict, catalog: dict) -> dict:
    """The request body for Groq's chat completions endpoint."""
    system, user = _prompt(message, context, catalog)
    return {
        "model": groq_model(),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "mickey_parse",
                "strict": True,
                "schema": SCHEMA,
            },
        },
        "temperature": 0,
        "max_completion_tokens": 1024,
    }


def _build_gemini_payload(message: str, context: dict, catalog: dict) -> dict:
    """The request body for Gemini's generateContent endpoint."""
    system, user = _prompt(message, context, catalog)
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        # No temperature: 3.5 Flash-Lite and later models ignore it.
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": SCHEMA,
            "maxOutputTokens": 1024,
        },
    }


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

    return None


async def _ask_groq(payload: dict) -> str | None:
    """Send one chat completion request and return the reply text."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.post(
                GROQ_URL,
                headers={
                    "Authorization": "Bearer " + groq_key(),
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        if response.status_code != 200:
            logger.warning(
                "Groq %s reply %s: %s",
                groq_model(),
                response.status_code,
                _clip(getattr(response, "text", "")),
            )
            return None
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            logger.warning("Groq %s gave no text", groq_model())
            return None
        return content
    except Exception as exc:
        logger.warning("Groq request failed: %s: %s", type(exc).__name__, _clip(str(exc)))
        return None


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


async def parse_question(
    message: str,
    context: dict,
    catalog: dict,
    today: date | None = None,
) -> str | None:
    """Ask the AI service to sort an unmatched question into a rule-shaped question."""
    which = provider()
    if which == "groq":
        content = await _ask_groq(_build_payload(message, context, catalog))
    elif which == "gemini":
        content = await _ask_gemini(_build_gemini_payload(message, context, catalog))
    else:
        return None
    if not content:
        return None
    try:
        parsed = json.loads(content)
    except Exception:
        logger.warning("%s reply was not JSON: %s", which, _clip(content))
        return None
    question = question_from_parse(parsed, catalog, today=today)
    if not question:
        logger.warning("%s parse gave no usable question: %s", which, _clip(content))
        return None
    return question
