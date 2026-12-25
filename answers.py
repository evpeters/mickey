"""Mickey answer engine.

The Python rules read live wait times and park hours, then answer with park
logic: intent detection, ride matching and formatted answer cards. It asks a
short follow-up when the question is unclear. When the rules cannot match a
question and an AI key (OPENROUTER_API_KEY, GEMINI_API_KEY or GROQ_API_KEY) is
set, ai.py asks that service to turn it into a question the rules can answer.
"""

from __future__ import annotations

import difflib
import re
from datetime import date, datetime, timedelta

import ai
import data as parkdata
from data import (
    ET,
    PARKS,
    MAIN_PARKS,
    DataError,
    best_window,
    clock,
    day_info,
    forecast_profile,
    hourly_profile,
    name_key,
    park_live,
    park_schedule,
    park_state,
    typical_wait,
    world_live,
)

# Nicknames map to words that appear in the real ride name.
NICKNAMES = {
    "dumbo": "dumbo the flying elephant",
    "peter pan": "peter pan's flight",
    "mine train": "seven dwarfs mine train",
    "seven dwarfs": "seven dwarfs mine train",
    "tron": "tron lightcycle",
    "space mountain": "space mountain",
    "big thunder": "big thunder mountain railroad",
    "haunted mansion": "haunted mansion",
    "pirates": "pirates of the caribbean",
    "jungle cruise": "jungle cruise",
    "small world": "it's a small world",
    "peoplemover": "tomorrowland transit authority peoplemover",
    "people mover": "tomorrowland transit authority peoplemover",
    "buzz": "buzz lightyear's space ranger spin",
    "barnstormer": "the barnstormer",
    "tiana": "tiana's bayou adventure",
    "bayou": "tiana's bayou adventure",
    "guardians": "guardians of the galaxy cosmic rewind",
    "cosmic rewind": "guardians of the galaxy cosmic rewind",
    "frozen": "frozen ever after",
    "ratatouille": "remy's ratatouille adventure",
    "remy": "remy's ratatouille adventure",
    "flight of passage": "avatar flight of passage",
    "fop": "avatar flight of passage",
    "avatar": "avatar flight of passage",
    "navi": "na'vi river journey",
    "na'vi": "na'vi river journey",
    "kilimanjaro": "kilimanjaro safaris",
    "safari": "kilimanjaro safaris",
    "everest": "expedition everest",
    "dinosaur": "dinosaur",
    "rise": "star wars rise of the resistance",
    "resistance": "star wars rise of the resistance",
    "smugglers run": "millennium falcon smugglers run",
    "falcon": "millennium falcon smugglers run",
    "slinky": "slinky dog dash",
    "toy story mania": "toy story mania",
    "mania": "toy story mania",
    "tower": "tower of terror",
    "tot": "tower of terror",
    "rock n roller": "rock n roller coaster starring aerosmith",
    "rock n roll": "rock n roller coaster starring aerosmith",
    "runaway railway": "mickey and minnie's runaway railway",
    "mickey and minnie": "mickey and minnie's runaway railway",
    "soarin": "soarin' around the world",
    "test track": "test track",
    "mission space": "mission space",
    "spaceship earth": "spaceship earth",
    "living with the land": "living with the land",
    "figment": "journey into imagination with figment",
    "nemo": "nemo",
    "turtle talk": "turtle talk with crush",
    "star tours": "star tours",
    "muppet": "muppet vision",
    "alien swirling": "alien swirling saucers",
    "swirling saucers": "alien swirling saucers",
    "triceratops": "triceratop spin",
    "tough to be a bug": "tough to be a bug",
    "lion king": "festival of the lion king",
    "indiana jones": "indiana jones epic stunt spectacular",
    "beauty and the beast": "beauty and the beast live on stage",
    "frozen sing along": "frozen sing along",
    "lightning mcqueen": "lightning mcqueen's racing academy",
    "country bear": "country bear musical jamboree",
    "monsters inc": "monsters inc laugh floor",
    "laugh floor": "monsters inc laugh floor",
    "carousel of progress": "carousel of progress",
    "hall of presidents": "hall of presidents",
    "tiki room": "enchanted tiki room",
    "swiss family": "swiss family treehouse",
    "magic carpets": "magic carpets of aladdin",
    "aladdin": "magic carpets of aladdin",
    "astro orbiter": "astro orbiter",
    "speedway": "tomorrowland speedway",
    "philharmagic": "mickey's philharmagic",
    "three caballeros": "gran fiesta tour",
    "american adventure": "the american adventure",
    "finding nemo": "finding nemo the big blue",
    "safari": "kilimanjaro safaris",
    "flight of the avatar": "avatar flight of passage",
    "star wars": "star wars",
    "fantasmic": "fantasmic",
    "happily ever after": "happily ever after",
    "festival of fantasy": "festival of fantasy",
    "luminous": "luminous",
    "teacups": "mad tea party",
    "tea cups": "mad tea party",
    "mad tea": "mad tea party",
    "thunder": "big thunder mountain railroad",
    "haunted": "haunted mansion",
    "mermaid": "the little mermaid",
    "toy story": "toy story mania",
    "alien": "alien swirling saucers",
    "muppets": "muppet vision",
    "aerosmith": "rock n roller coaster starring aerosmith",
    "indiana": "indiana jones epic stunt spectacular",
}

# Nighttime fireworks shows. Keep this list in step with FIREWORK_RE in
# static/app.js: a show that plays the animation should also get show times.
NIGHT_SHOWS = [
    ("happily ever after", "mk", "Happily Ever After"),
    ("fantasmic", "hs", "Fantasmic!"),
    ("luminous", "epcot", "Luminous The Symphony of Us"),
    ("epcot forever", "epcot", "Epcot Forever"),
    ("illuminations", "epcot", "IllumiNations: Reflections of Earth"),
    ("harmonious", "epcot", "Harmonious"),
    ("disney enchantment", "mk", "Disney Enchantment"),
    ("galactic spectacular", "hs", "Star Wars: A Galactic Spectacular"),
    ("spooky spectacular", "mk", "Disney's Not-So-Spooky Spectacular"),
    ("jingle bell jingle bam", "hs", "Jingle Bell, Jingle BAM!"),
    ("wishes", "mk", "Wishes"),
]

PARK_WORDS = {
    "mk": ["magic kingdom", "magic kingdom park", "mk", "the kingdom"],
    "epcot": ["epcot", "epc", "world showcase", "world celebration"],
    "hs": ["hollywood studios", "hollywood studio", "hollywood", "mgm", "hs"],
    "ak": ["animal kingdom", "animal kingdom theme park", "dak", "ak"],
    "tl": ["typhoon lagoon", "typhoon"],
    "bb": ["blizzard beach", "blizzard"],
}

PARK_STOPWORDS = {
    "magic", "kingdom", "animal", "hollywood", "studios", "epcot", "resort",
    "water", "park", "theme", "disney", "world", "walt", "orlando",
}

STOPWORDS = PARK_STOPWORDS | {
    "ride", "rides", "wait", "waits", "waiting", "weight", "time", "times",
    "line", "lines", "queue", "queues", "how", "long", "is", "are", "the", "a",
    "an", "at", "in", "on", "for", "what", "whats", "when", "where", "which",
    "who", "why", "best", "go", "going", "gone", "should", "i", "we", "you",
    "me", "my", "our", "us", "now", "right", "currently", "today", "tonight",
    "tomorrow", "this", "that", "it", "its", "minute", "minutes", "min", "mins",
    "or", "and", "vs", "versus", "with", "about", "over", "to", "of", "do", "does",
    "did", "can", "could", "tell", "show", "give", "get", "have", "has", "had",
    "there", "any", "some", "good", "better", "worse", "worst", "longest",
    "shortest", "shorter", "longer", "busy", "busiest", "crowded", "crowds",
    "open", "opens", "close", "closes", "closing", "closed", "hours", "hour",
    "least", "most", "much", "many", "more", "less", "than", "mean", "median",
    "average", "compare", "between", "option", "options", "choice", "want",
    "need", "know", "think", "like", "also", "still", "from", "by", "be",
    "will", "was", "were", "been", "would", "please", "thanks", "status",
    "down", "operating", "up", "latest", "update", "updated", "check",
    "recommend", "suggest", "should", "after", "before", "next", "last",
    "first", "early", "late", "morning", "afternoon", "evening", "night",
    "stay", "staying", "trip", "visit", "day", "days", "week", "weekend",
}

BEST_WORDS = (
    "best time", "best hour", "best ride", "when should", "when to", "what time", "least busy",
    "quietest", "shortest line", "shortest wait", "lowest wait", "less busy",
    "lightest", "best window", "avoid the line", "avoid the queue",
)
HOURS_WORDS = ("hour", "hours", "open", "opens", "close", "closes", "closing", "closing time", "shut")
COMPARE_WORDS = ("worse", "better", "vs", "versus", "compare", "or ", "longer", "shorter", "busier", "quieter")
SHORTEST_WORDS = ("shortest", "least busy", "quietest", "what should", "what next", "where should", "next ride", "low wait", "under ")
LONGEST_WORDS = ("longest", "worst", "busiest", "highest", "most crowded", "biggest wait")

SHOW_WORDS = r"\b(shows?|showtimes?|parades?|fireworks|cavalcade)\b"
CLOSED_WORDS = r"\b(closed|down|broken|refurbished|refurbishment|shut|unavailable)\b"
FOOD_WORDS = (
    r"\b(restaurants?|dining|eat|eating|food|breakfast|lunch|dinner|snack|cafe|menus?|reservations?|"
    r"quick service|table service)\b"
)
# Food words that clearly ask about food, not a meal name inside a ride question.
FOOD_STRONG = (
    r"\b(restaurants?|dining|eat|eating|food|snack|cafe|menus?|reservations?|"
    r"quick service|table service)\b"
)
LIGHTNING_WORDS = (
    r"\b(lightning|lightening|fast ?pass(es)?|fast ?lane|genie(\+|\s*plus)?|premier pass|multi ?pass|"
    r"priority pass|express pass|line skip|queue skip|skip the (line|queue)|return (window|time)|"
    r"reserve a (time|ride)|pass(es)?)\b"
)
# "pass" is also a verb: "do I pass the castle on the way?" is not a pass question.
LIGHTNING_VERB = r"\bpass(es|ed|ing)? (by|through|on|over|along|to|into|the|it|him|her|them)\b"

# A day plan question: an explicit plan word, or a park-day clue like kids or an end time.
PLAN_WORDS = re.compile(
    r"\b(?:plan|plans|planning|itinerary|rope drop|day plan|game plan|"
    r"what should (?:we|i) do|what to do|how should (?:we|i) (?:spend|start)|where should (?:we|i) (?:go|start)|how do (?:we|i) (?:spend|plan))\b"
)
PLAN_CUES = re.compile(
    r"\b(?:kids?|children|child|toddler|family|years?[ -]?old|"
    r"until \d|till \d|by \d{1,2}(?::\d{2})?\s*(?:am|pm))\b"
)
# A recap of the day as a whole, not a question about one ride or one park's waits.
RECAP_WORDS = re.compile(
    r"\b(?:recap|daily (?:recap|summary|brief|overview)|today'?s? (?:recap|summary|overview)|"
    r"summar(?:y|ize|ise)|overview|how (?:does|is) (?:today|the day|it) look(?:ing)?|"
    r"how'?s today|how are (?:the )?parks today|today at a glance)\b"
)

# Questions this app cannot answer. Each reply says what Mickey can do instead.
OFFTOPIC = [
    (
        ("ticket", "tickets", "price", "prices", "cost",
         "annual pass", "park pass", "season pass", "after hours", "party ticket"),
        "I do not sell tickets or passes, and I do not know prices. My Disney Experience and disneyworld.com "
        "handle those. I can help with waits, hours, show times and closed rides.",
    ),
    (
        ("hotel", "resort hotel", "accommodation", "check in", "check out"),
        "I do not cover hotels or resort stays. I can still help with waits, hours, show times and closed rides.",
    ),
    (
        ("weather", "rain", "storm", "temperature", "humidity"),
        "I do not have a weather feed. I can tell you which rides are down and which lines are short right now.",
    ),
    (
        ("restroom", "bathroom", "toilet", "baby care"),
        "I do not have a park map. The map in My Disney Experience shows restrooms and baby care centers.",
    ),
    (
        ("monorail", "skyliner", "bus stop", "parking", "uber", "lyft"),
        "I do not cover transport or parking. I can help with waits, hours, show times and closed rides.",
    ),
]

SHOW_FALLBACKS = [
    "What's closed right now?",
    "What time is Fantasmic?",
    "Which park has the longest waits?",
]


def topic_key(text: str) -> str:
    return name_key(text)


def expand(text: str) -> str:
    low = topic_key(text)
    extra = [target for phrase, target in NICKNAMES.items() if phrase in low]
    return (low + " " + " ".join(extra)).strip()


def night_show(text: str) -> dict | None:
    """The first named Walt Disney World night show in the text, if any."""
    low = name_key(text)
    best = None
    for phrase, park, name in NIGHT_SHOWS:
        match = re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", low)
        if match and (best is None or match.start() < best["pos"]):
            best = {"pos": match.start(), "phrase": phrase, "park": park, "name": name}
    return best


def is_fireworks_show(name: str) -> bool:
    low = name_key(name)
    if "firework" in low:
        return True
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", low)
        for phrase, _, _ in NIGHT_SHOWS
    )


def named_show_ride(found: dict, pool: list[dict]) -> dict:
    """The live show entry for a named show, or a placeholder when it is not posted."""
    pattern = rf"(?<![a-z0-9]){re.escape(found['phrase'])}(?![a-z0-9])"
    for ride in pool:
        if ride.get("type") != "SHOW" or ride.get("park") != found["park"]:
            continue
        if any(re.search(pattern, alias) for alias in ride.get("aliases", [])):
            return ride
    return {
        "id": "show:" + name_key(found["name"]),
        "name": found["name"],
        "type": "SHOW",
        "park": found["park"],
        "aliases": [found["phrase"], name_key(found["name"])],
    }


def tokens(text: str, drop: set[str] | None = None) -> list[str]:
    drop = STOPWORDS if drop is None else drop
    out = []
    for token in re.findall(r"[a-z0-9']+", name_key(text)):
        token = token.replace("'s", "").replace("'", "")
        if token not in drop and len(token) > 1:
            out.append(token)
    return out


def detect_parks(text: str) -> list[str]:
    low = " " + topic_key(text) + " "
    found: list[tuple[int, str]] = []
    for key, phrases in PARK_WORDS.items():
        for phrase in phrases:
            if re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", low):
                found.append((len(phrase), key))
                break
    found.sort(key=lambda x: -x[0])
    out = []
    for _, key in found:
        if key not in out:
            out.append(key)
    return out


async def ride_pool() -> list[dict]:
    live = await world_live()
    pool: dict[str, dict] = {}
    for park in live.values():
        for ride in park["rides"]:
            pool[ride["id"]] = {**ride, "park": park["key"]}
    for item in await parkdata.all_ride_names():
        if item["id"] not in pool:
            pool[item["id"]] = {
                "id": item["id"],
                "name": item["name"],
                "type": item["type"],
                "park": item["park"],
                "status": "UNKNOWN",
                "wait": None,
                "aliases": item["aliases"],
            }
    return list(pool.values())


def fuzzy_ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def alias_fuzzy(text: str, alias: str) -> float:
    """Best similarity between a ride alias and any run of words in the text."""
    words = name_key(text).split()
    size = len(alias.split())
    if not size or len(words) < size:
        return 0.0
    best = 0.0
    for start in range(len(words) - size + 1):
        ratio = fuzzy_ratio(" ".join(words[start:start + size]), alias)
        if ratio > best:
            best = ratio
    return best


def score_rides(text: str, pool: list[dict]) -> list[tuple[float, dict]]:
    """Every ride that fits the text, with a score, best first.

    A single shared word is not enough: "space coaster" must not pick Buzz
    Lightyear's Space Ranger Spin just because both contain "space".
    """
    low = expand(text)
    query_tokens = tokens(text)
    scored: dict[str, tuple[float, dict]] = {}

    for ride in pool:
        score = 0.0
        for alias in ride.get("aliases", []):
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                score = max(score, 100 + len(alias))
        name_tokens = set(tokens(ride["name"]))
        query = set(query_tokens)
        if name_tokens and query:
            overlap = len(name_tokens & query) / len(name_tokens)
            if name_tokens <= query:
                score = max(score, 92)
            elif query <= name_tokens and len(query) <= 2:
                score = max(score, 78 - len(name_tokens))
            elif overlap >= 0.6:
                score = max(score, 60 + overlap * 10)

        # Small typos: "spash mountain", "dumboo".
        if score < 80:
            for alias in ride.get("aliases", []):
                if len(alias) >= 6:
                    ratio = alias_fuzzy(text, alias)
                    if ratio >= 0.80:
                        score = max(score, 70 + ratio * 20)
        # Every word matches a word in the name: "rise of resistence", "tower of terr".
        if score < 80 and len(query_tokens) >= 2 and name_tokens:
            def word_fits(word: str) -> bool:
                for name in name_tokens:
                    if fuzzy_ratio(word, name) >= 0.85:
                        return True
                    if len(word) >= 3 and len(name) > len(word) and name.startswith(word):
                        return True
                return False

            if all(word_fits(word) for word in query_tokens):
                score = max(score, 80)

        if score:
            scored[ride["id"]] = (score, ride)

    ranked = sorted(scored.values(), key=lambda item: -item[0])
    return [(score, ride) for score, ride in ranked if score >= 55]


def match_rides(text: str, pool: list[dict], limit: int = 4) -> list[dict]:
    return [ride for score, ride in score_rides(text, pool)[:limit]]


def unsure_match(scored: list[tuple[float, dict]]) -> bool:
    """True when the rules are not sure which ride the guest means.

    That covers a tie for first place, and a weak score (under 80) that is
    within 2 points of the next ride. Confident matches never come here.
    """
    if not scored:
        return False
    top = scored[0][0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    if len(scored) > 1 and second == top:
        return True
    return top < 80 and top - second <= 2


COMPARE_SPLIT = re.compile(r"\s+(?:or|vs\.?|versus|against)\s+", re.IGNORECASE)
COMPARE_WORD = re.compile(r"\b(?:compare|comparison|vs|versus|better|worse|shorter|longer|faster|which)\b")


def find_compare_rides(text: str, pool: list[dict]) -> list[dict]:
    """Rides named on two or more sides of a compare question, in the order asked."""
    rides = [ride for ride in pool if (ride.get("type") or "").upper() != "SHOW"]
    parts = COMPARE_SPLIT.split(text or "")
    found: list[dict] = []
    seen: set[str] = set()
    if len(parts) >= 2:
        for part in parts:
            matches = match_rides(part, rides, limit=1)
            if not matches:
                continue
            ride = matches[0]
            if ride["id"] not in seen:
                seen.add(ride["id"])
                found.append(ride)
        if len(found) >= 2:
            return found[:3]
        found, seen = [], set()
    # "compare Space Mountain and Big Thunder": one text holds both names.
    if COMPARE_WORD.search(name_key(text)):
        for ride in match_rides(text, rides, limit=3):
            if ride["id"] not in seen:
                seen.add(ride["id"])
                found.append(ride)
        if len(found) >= 2:
            return found[:3]
    return []


# ---------------------------------------------------------------- blocks


def tone_for(wait: int | None) -> tuple[str, str]:
    if wait is None:
        return "muted", "No wait posted"
    if wait >= 80:
        return "hot", "Very long"
    if wait >= 45:
        return "high", "Long"
    if wait >= 20:
        return "mid", "Moderate"
    return "low", "Short"


def as_of_label(fetched_at: float | None) -> str:
    """The park clock time the data was read. True forever, even in old chat."""
    if not fetched_at:
        return "Update time unknown"
    return "As of " + clock(datetime.fromtimestamp(fetched_at, ET))


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def show_clock(dt: datetime | None) -> str:
    return dt.strftime("%-I:%M %p") if dt else "--"


def shorten(text: str, limit: int = 46) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "october": 10,
    "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


def day_label(day: date | None) -> str:
    if not day:
        return "today"
    return day.strftime("%a, %b %-d")


def parse_day(text: str, now: datetime | None = None) -> date | None:
    """A park date from words like tomorrow, Friday, Dec 24 or 12/24."""
    now = now or datetime.now(ET)
    today = now.date()
    low = topic_key(text)

    if "day after tomorrow" in low:
        return today + timedelta(days=2)
    if re.search(r"\btomorrow\b", low):
        return today + timedelta(days=1)
    if re.search(r"\btonight\b", low):
        return today

    def build(month: int, day_number: int, year: int | None) -> date | None:
        try:
            if year and year < 100:
                year += 2000
            if year:
                return date(year, month, day_number)
            made = date(today.year, month, day_number)
            if made < today - timedelta(days=1):
                made = date(today.year + 1, month, day_number)
            return made
        except ValueError:
            return None

    months = "|".join(MONTHS)

    match = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", low)
    if match:
        found = build(
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)) if match.group(3) else None,
        )
        if found:
            return found

    match = re.search(rf"\b({months})[a-z]*\.?\s+(\d{{1,2}})\b", low)
    if match:
        found = build(MONTHS[match.group(1)], int(match.group(2)), None)
        if found:
            return found

    match = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({months})\b", low)
    if match:
        found = build(MONTHS[match.group(2)], int(match.group(1)), None)
        if found:
            return found

    for name, index in WEEKDAYS.items():
        if re.search(rf"\b{name}\b", low):
            delta = (index - today.weekday()) % 7 or 7
            return today + timedelta(days=delta)
    return None


def off_topic(low: str, context: dict) -> dict | None:
    for words, reply in OFFTOPIC:
        for word in words:
            if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", low):
                return {
                    "text": reply,
                    "blocks": [],
                    "suggestions": list(SHOW_FALLBACKS),
                    "context": {**context, "intent": "offtopic"},
                }
    return None


async def park_view(key: str, world: dict[str, dict] | None = None) -> dict:
    """The one park view: rides, restaurants, hours, state and wait age."""
    park = (world or {}).get(key)
    if park and "info" in park and "state" in park:
        return park
    return await parkdata.park_view(key)


def ride_block(ride: dict, park: dict, extra_stats: list[dict] | None = None) -> dict:
    tone, label = tone_for(ride.get("wait"))
    stats = extra_stats or []
    return {
        "type": "hero",
        "eyebrow": ride["name"],
        "value": str(ride["wait"]) if ride.get("wait") is not None else "—",
        "unit": "min" if ride.get("wait") is not None else "",
        "label": "Standby wait" if ride.get("wait") is not None else "No standby wait",
        "badge": {"text": label, "tone": tone},
        "park": park["name"] if park else PARKS.get(ride.get("park"), {}).get("name", ""),
        "meta": as_of_label(
            ride.get("updated_at")
            or (park.get("wait_at") if park else None)
            or (park.get("fetched_at") if park else None)
        ),
        "side": stats,
    }


def bars_block(title: str, rows: list[dict]) -> dict:
    return {"type": "bars", "title": title, "rows": rows}


def ride_suggestions(ride: dict | None, park_key: str | None) -> list[str]:
    park_name = PARKS.get(park_key, {}).get("name", "the park") if park_key else "the parks"
    out = []
    if ride:
        out.append(f"Best time for {ride['name']}")
    out.append(f"How busy is {park_name}?")
    out.append("Which park has the longest waits?")
    return out[:3]


# ---------------------------------------------------------------- answers


async def answer_ride_wait(ride: dict, world: dict[str, dict], context: dict) -> dict:
    park_key = ride.get("park") or context.get("park")
    park = None
    if park_key:
        try:
            park = await park_view(park_key, world)
        except DataError:
            park = None
    if park is None:
        return unknown("I could not reach the live wait data for that ride. Try again in a moment.", context)

    fresh = next((r for r in park["rides"] if r["id"] == ride["id"]), ride)
    name = fresh["name"]
    wait = fresh.get("wait")
    status = (fresh.get("status") or "").upper()
    stats = park["stats"]
    median = stats.get("median")
    tone, label = tone_for(wait)

    side = [
        {"label": "Park median", "value": parkdata.minutes_label(median)},
        {"label": "Longest here", "value": (
            f"{stats['longest']['wait']} min" if stats.get("longest") else "--"
        )},
    ]
    slot = pick_lightning(fresh, datetime.now(ET))
    if slot:
        side.append({
            "label": "Premier Pass" if slot["paid"] else "Lightning Lane",
            "value": window_label(slot["start"], slot["end"]),
        })
    if fresh.get("single_rider") is not None:
        side.append({"label": "Single rider", "value": f"{fresh['single_rider']} min"})

    blocks: list[dict] = [ride_block(fresh, park, side)]
    lines: list[str] = []

    if status in ("DOWN", "CLOSED") and wait is None:
        if status == "DOWN":
            text = f"{name} is temporarily down right now, so no wait is posted. Check again in a few minutes."
        else:
            text = f"{name} is not operating right now."
        if park.get("info", {}) and not park["info"].get("closed"):
            text += f" The rest of {park['name']} is still running."
        blocks.append({
            "type": "note",
            "text": "Wait times come from the parks and can lag a few minutes. Refresh by asking again.",
        })
        return {
            "text": text,
            "blocks": blocks,
            "suggestions": ride_suggestions(None, park_key),
            "context": {"ride_id": fresh["id"], "ride_name": name, "park": park_key, "intent": "ride_wait"},
        }

    if wait is None:
        text = f"No standby wait is posted for {name} right now."
        if fresh.get("type") == "SHOW":
            text += " It is a show, so it has showtimes instead of a line."
        blocks.append({"type": "note", "text": f"{park['name']} median wait is {parkdata.minutes_label(median)}."})
    else:
        text = f"{name} is at {wait} minutes right now."
        if median is not None:
            diff = wait - median
            if abs(diff) <= 5:
                text += f" That is close to the {park['name']} median of {median} minutes."
            elif diff > 0:
                text += f" That is {diff} minutes above the {park['name']} median of {median} minutes."
            else:
                text += f" That is {abs(diff)} minutes below the {park['name']} median of {median} minutes."
        if wait >= 75:
            text += " Expect close to an hour or more in line."

    if (park.get("state") or {}).get("state") == "closed" and park.get("info"):
        nxt = park["info"].get("next_open_date")
        text += f" Note: {park['name']} is closed today." + (f" It next opens on {nxt}." if nxt else "")

    if fresh.get("single_rider") is not None and wait and fresh["single_rider"] + 15 < wait:
        blocks.append({
            "type": "note",
            "text": f"Single rider is much shorter: {fresh['single_rider']} min.",
        })

    return {
        "text": text,
        "blocks": blocks,
        "suggestions": ride_suggestions(fresh, park_key),
        "context": {"ride_id": fresh["id"], "ride_name": name, "park": park_key, "intent": "ride_wait"},
    }


async def answer_ride_best(ride: dict, world: dict[str, dict], context: dict, day: date | None = None) -> dict:
    park_key = ride.get("park") or context.get("park")
    park = None
    if park_key:
        try:
            park = await park_view(park_key, world)
        except DataError:
            park = None
    if not park:
        return unknown("I could not reach the live data for that ride. Try again in a moment.", context)

    fresh = next((r for r in park["rides"] if r["id"] == ride["id"]), ride)
    now = datetime.now(ET)
    other_day = bool(day and day != now.date())
    info = park.get("info")
    if other_day:
        try:
            info = day_info(await park_schedule(park_key), day)
        except DataError:
            info = None
    blocks: list[dict] = []
    current = None if other_day else fresh.get("wait")

    park_state_name = (park.get("state") or {}).get("state")
    closed_now = False if other_day else park_state_name == "closed"
    late = bool(
        not other_day
        and park_state_name == "open"
        and info
        and info.get("closes")
        and now >= info["closes"]
    )

    # For today the park posts its own forecast. It is newer than our history.
    forecast = None if closed_now or other_day else parkdata.forecast_profile(fresh)
    profile = forecast
    if profile is None:
        try:
            profile = await hourly_profile(fresh["id"], park_key, 6)
        except DataError:
            profile = None

    window = best_window(profile, info, now, allow_past=closed_now or other_day or late)

    if profile and window:
        window_label = window["label"]
        if other_day:
            if not info or info.get("closed"):
                text = f"{park['name']} is closed on {day_label(day)}."
            else:
                text = (
                    f"On {day_label(day)}, the quietest stretch for {fresh['name']} is usually "
                    f"{window_label}, at about {window['value']} minutes."
                )
                text += f" {park['name']} is open {clock(info['opens'])} to {clock(info['closes'])}."
        elif late:
            text = (
                f"{park['name']} is still running rides after its posted close at "
                f"{clock(info['closes'])}. The quietest stretch today was {window_label}, "
                f"at about {window['value']} minutes."
            )
        elif closed_now:
            text = (
                f"{park['name']} is closed for today. On a normal day the quietest stretch "
                f"for {fresh['name']} is {window_label}, at about {window['value']} minutes. "
                "Aim for that window on your next park day."
            )
        else:
            if forecast:
                text = (
                    f"For the rest of today, the best time for {fresh['name']} is "
                    f"{window_label}, at about {window['value']} minutes."
                )
            else:
                text = (
                    f"The quietest stretch for {fresh['name']} is usually {window_label}, "
                    f"at about {window['value']} minutes."
                )
            if current is not None:
                text += f" It is {current} minutes right now."
            if window["is_now"]:
                text += " That window is now, so go soon."
            elif window["start"] < now:
                text += " That window has passed for today."
            else:
                text += f" Head over around {window['start'].strftime('%-I:%M %p')}."

        opening = info["opens"].hour if info and info.get("opens") else 9
        closing = info["closes"].hour if info and info.get("closes") else 22
        points = []
        for hour in range(opening, min(closing + 1, 24)):
            value = profile["hours"].get(hour)
            if value is None:
                continue
            stamp = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            points.append({"label": stamp.strftime("%-I %p"), "value": value})
        if points:
            blocks.append({
                "type": "timeline",
                "title": (
                    f"Forecast wait by hour — {fresh['name']}" if forecast else
                    f"Typical wait by hour — {fresh['name']}" if not other_day else
                    f"Typical wait by hour — {fresh['name']} ({day_label(day)})"
                ),
                "unit": "min",
                "points": points,
                "best": window_label,
                "bestValue": window["value"],
                "isNow": False if other_day else window["is_now"],
                "caption": (
                    f"ThemeParks.wiki forecast for today ({profile['samples']} hourly points)."
                    if forecast else
                    f"Median of {profile['samples']} readings over {len(profile['dates'])} days "
                    f"at {park['name']}."
                ),
            })

        typical_now = typical_wait(profile, now)
        if typical_now is not None and current is not None and not closed_now and not other_day:
            diff = current - typical_now
            usual = "forecast" if forecast else "usual wait"
            if diff <= -8:
                blocks.append({"type": "note", "text": f"Right now is {abs(diff)} min below the {usual} at this hour."})
            elif diff >= 12:
                blocks.append({"type": "note", "text": f"Right now is {diff} min above the {usual} at this hour."})
    else:
        if other_day:
            text = (
                f"I do not have enough recorded wait history for {fresh['name']} yet. "
                f"On {day_label(day)}, a good rule for {park['name']}: go in the first hour after "
                "opening, or in the last 90 minutes before close."
            )
        else:
            text = (
                f"I do not have enough recorded wait history for {fresh['name']} yet. "
                f"A good rule for {park['name']}: go in the first hour after opening, "
                "or in the last 90 minutes before close."
            )
        blocks.append({
            "type": "note",
            "text": "The parks release history with a delay. Ask again later and the answer gets sharper.",
        })

    if info and info.get("closes") and not closed_now and not late and not other_day:
        text += f" {park['name']} closes at {clock(info['closes'])} today."

    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How long is the wait for {fresh['name']}?",
            f"How busy is {park['name']}?",
            "Which park has the longest waits?",
        ],
        "context": {"ride_id": fresh["id"], "ride_name": fresh["name"], "park": park_key, "intent": "ride_best"},
    }


def _no_wait_line(item: dict) -> str:
    name = item["ride"]["name"]
    if item["status"] == "DOWN":
        return f"{name} is temporarily down right now."
    if item["status"] == "CLOSED":
        return f"{name} is not operating right now."
    return f"{name} has no standby wait posted right now."


async def answer_compare_rides(rides: list[dict], world: dict[str, dict], context: dict) -> dict:
    items = []
    for ride in rides:
        park_key = ride.get("park") or ""
        park = world.get(park_key) or {}
        fresh = next((r for r in park.get("rides", []) if r.get("id") == ride.get("id")), None) or ride
        wait = fresh.get("wait")
        if isinstance(wait, bool) or not isinstance(wait, (int, float)):
            wait = None
        status = (fresh.get("status") or "").upper()
        if wait is None and status == "OPERATING":
            status = "UNKNOWN"
        items.append({
            "ride": fresh,
            "park_key": park_key,
            "park": park,
            "park_name": PARKS.get(park_key, {}).get("name") or park.get("name") or "",
            "wait": int(wait) if wait is not None else None,
            "status": status,
        })

    with_waits = sorted(
        (item for item in items if item["wait"] is not None),
        key=lambda item: (item["wait"], item["ride"]["name"].lower()),
    )
    without = [item for item in items if item["wait"] is None]
    ordered = with_waits + without
    best = with_waits[0] if with_waits else None
    diff = with_waits[1]["wait"] - best["wait"] if len(with_waits) >= 2 else 0
    has_diff = diff > 0
    tied = len(with_waits) >= 2 and diff == 0

    rows = []
    for item in ordered:
        ride = item["ride"]
        wait = item["wait"]
        tone, _ = tone_for(wait)
        median = (item["park"].get("stats") or {}).get("median")
        row = {
            "name": ride["name"],
            "parkKey": item["park_key"] if item["park_key"] in MAIN_PARKS else "",
            "park": item["park_name"],
            "wait": wait,
            "tone": tone,
            "status": "",
            "diff": "",
            "sub": "",
            "highlight": has_diff and item is best,
        }
        if wait is None:
            if item["status"] == "DOWN":
                row["status"] = "Down"
                row["sub"] = "Temporarily down right now"
            elif item["status"] == "CLOSED":
                row["status"] = "Closed"
                row["sub"] = "Not operating right now"
            else:
                row["status"] = "No wait"
                row["sub"] = "No standby wait posted"
        elif has_diff and item is best:
            row["diff"] = f"{diff} min less"
            row["sub"] = "Shorter line right now" if len(with_waits) == 2 else "Shortest line right now"
        elif tied and wait == best["wait"]:
            row["sub"] = "Tied for shortest right now"
        elif median is not None:
            gap = wait - median
            if abs(gap) <= 5:
                row["sub"] = f"Close to {item['park_name']} median"
            else:
                side = "above" if gap > 0 else "below"
                row["sub"] = f"{abs(int(gap))} min {side} {item['park_name']} median"
        rows.append(row)

    pick = None
    if has_diff:
        pick_tone, _ = tone_for(best["wait"])
        pick = {
            "label": "Ride now",
            "name": best["ride"]["name"],
            "wait": best["wait"],
            "tone": pick_tone,
        }

    names = [item["ride"]["name"] for item in ordered]
    if has_diff:
        text = f"{names[0]} is {diff} min shorter than {names[1]} right now."
    elif tied:
        text = f"{names[0]} and {names[1]} are tied at {best['wait']} min right now."
    elif len(with_waits) == 1:
        text = f"{names[0]} is at {with_waits[0]['wait']} min right now."
    else:
        text = " ".join(_no_wait_line(item) for item in ordered)
    if len(with_waits) > 2:
        rest = "; ".join(f"{item['ride']['name']} is at {item['wait']} min" for item in with_waits[2:])
        text += f" {rest[0].upper()}{rest[1:]}."
    if with_waits:
        for item in without:
            text += " " + _no_wait_line(item)

    focus = best or ordered[0]
    focus_write = focus["park_key"] if focus["park_key"] in MAIN_PARKS else context.get("park", "")
    return {
        "text": text,
        "blocks": [{"type": "compare", "rows": rows, "pick": pick}],
        "suggestions": [
            f"Best time for {names[0]}",
            f"How busy is {focus['park_name']}?" if focus["park_name"] else "Which park has the longest waits?",
            "Which park has the longest waits?",
        ],
        "context": {"park": focus_write, "intent": "compare_rides"},
    }


async def answer_compare_parks(keys: list[str], world: dict[str, dict], context: dict) -> dict:
    keys = [k for k in keys if k in world] or MAIN_PARKS
    ranked = sorted(
        (world[k] for k in keys if k in world),
        key=lambda p: (p["stats"]["median"] is None, -(p["stats"]["median"] or 0)),
    )
    with_waits = [p for p in ranked if p["stats"]["median"] is not None]
    if not with_waits:
        return unknown("The parks are not reporting waits right now. Try again in a few minutes.", context)

    top = with_waits[0]
    blocks: list[dict] = []
    rows = []
    for park in ranked:
        stats = park["stats"]
        state = park["state"]["label"] if park.get("state") else ""
        rows.append({
            "label": park["name"],
            "value": stats["median"] or 0,
            "display": parkdata.minutes_label(stats["median"]) if stats["median"] is not None else "No waits",
            "sub": " · ".join(x for x in [state, plural(stats["open_count"], "ride") + " open"] if x),
            "tone": "hot" if stats["median"] and stats["median"] >= 40 else ("mid" if stats["median"] and stats["median"] >= 20 else "low"),
            "highlight": park["key"] == top["key"],
        })
    blocks.append(bars_block("Median standby wait right now", rows))

    if len(keys) == 2:
        a, b = world[keys[0]], world[keys[1]]
        if a["stats"]["median"] is None or b["stats"]["median"] is None:
            closed = a if a["stats"]["median"] is None else b
            live = b if a["stats"]["median"] is None else a
            if live["stats"]["median"] is None:
                return unknown("Both of those parks are closed right now, so no waits are posted.", context)
            if closed.get("state", {}).get("state") in ("open", "before"):
                text = f"{closed['name']} has no ride waits posted right now. {live['name']} has a median of {live['stats']['median']} min."
            else:
                text = (
                    f"{closed['name']} is closed right now, so {live['name']} is the one with waits. "
                    f"Its median is {live['stats']['median']} min."
                )
            longest = live["stats"].get("longest")
            if longest:
                text += f" The longest line there is {longest['name']} at {longest['wait']} min."
            focus = live["key"]
            return {
                "text": text,
                "blocks": blocks,
                "suggestions": [
                    f"How busy is {live['name']}?",
                    f"Best time for {longest['name']}" if longest else "What should I ride next?",
                    "What time does the park close?",
                ],
                "context": {"park": focus, "intent": "compare_parks"},
            }
        diff = a["stats"]["median"] - b["stats"]["median"]
        if abs(diff) <= 3:
            text = (
                f"They are about level right now: {a['name']} has a median of "
                f"{a['stats']['median']} min and {b['name']} has {b['stats']['median']} min."
            )
        else:
            worse, better = (a, b) if diff > 0 else (b, a)
            text = (
                f"{worse['name']} is worse right now — median wait "
                f"{worse['stats']['median']} min, against {better['stats']['median']} min "
                f"at {better['name']}."
            )
        longest = a["stats"]["longest"] or b["stats"]["longest"]
        if longest:
            owner = a if longest in a["rides"] else b
            text += f" The longest line is {longest['name']} at {owner['name']}, {longest['wait']} min."
        focus = a["key"] if (a["stats"]["median"] or 0) <= (b["stats"]["median"] or 0) else b["key"]
    else:
        second = with_waits[1] if len(with_waits) > 1 else None
        text = f"{top['name']} has the longest waits today — median {top['stats']['median']} min."
        if second:
            text += f" {second['name']} is next at {second['stats']['median']} min."
        quietest = with_waits[-1]
        if quietest["key"] != top["key"]:
            text += f" The shortest median is {quietest['name']} at {quietest['stats']['median']} min."
        longest = top["stats"]["longest"]
        if longest:
            text += f" The longest line is {longest['name']} at {longest['wait']} min."
        focus = top["key"]

    if top.get("info") and top["state"]["state"] == "open":
        blocks.append({
            "type": "note",
            "text": f"{top['name']} is open until {clock(top['info']['closes'])}.",
        })

    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How busy is {top['name']}?",
            f"Best time for {top['stats']['longest']['name']}" if top["stats"].get("longest") else "What should I ride next?",
            "What time does Magic Kingdom close?",
        ],
        "context": {"park": focus, "intent": "compare_parks"},
    }


async def answer_park_busy(key: str, world: dict[str, dict], context: dict) -> dict:
    try:
        park = await park_view(key, world)
    except DataError:
        return unknown("I could not reach the live data for that park. Try again in a moment.", context)

    stats = park["stats"]
    state = park.get("state") or {"label": "", "state": "unknown"}
    info = park.get("info")
    median = stats["median"]
    tone, label = tone_for(median)
    side = [
        {"label": "Rides open", "value": str(stats["open_count"])},
        {"label": "Longest", "value": f"{stats['longest']['wait']} min" if stats.get("longest") else "--"},
        {"label": "Shortest", "value": f"{stats['shortest']['wait']} min" if stats.get("shortest") else "--"},
    ]
    blocks: list[dict] = [{
        "type": "hero",
        "eyebrow": park["name"],
        "value": str(median) if median is not None else "—",
        "unit": "min" if median is not None else "",
        "label": "Median standby wait",
        "badge": {"text": label, "tone": tone},
        "park": state.get("label", "") + (f" · {state.get('detail')}" if state.get("detail") else ""),
        "meta": as_of_label(park.get("wait_at") or park.get("fetched_at")),
        "side": side,
    }]

    if median is None:
        if state.get("state") == "closed":
            text = f"{park['name']} is closed for today."
            if info and not info.get("closed") and info.get("closes"):
                text += f" It closed at {clock(info['closes'])}."
            elif info and info.get("next_open_date"):
                text += f" It next opens on {info['next_open_date']}."
        else:
            text = f"{park['name']} is not reporting waits right now. {state.get('label', '')}".strip()
    else:
        text = (
            f"{park['name']} is at a median wait of {median} minutes right now, "
            f"with {stats['open_count']} rides reporting."
        )
        if stats.get("longest"):
            text += f" Longest line: {stats['longest']['name']} at {stats['longest']['wait']} min."
        if stats.get("shortest"):
            text += f" Shortest: {stats['shortest']['name']} at {stats['shortest']['wait']} min."
        if median >= 40:
            text += " That is a busy afternoon."
        elif median <= 15:
            text += " That is a light crowd."

    top = [r for r in park["rides"] if r["wait"] is not None and r["status"] == "OPERATING"]
    top.sort(key=lambda r: -(r["wait"] or 0))
    if top:
        blocks.append(bars_block(
            f"Longest lines at {park['name']}",
            [{
                "label": r["name"],
                "value": r["wait"],
                "display": f"{r['wait']} min",
                "sub": "Open" if r["status"] == "OPERATING" else r["status"].title(),
                "tone": "hot" if r["wait"] >= 60 else ("mid" if r["wait"] >= 30 else "low"),
            } for r in top[:5]],
        ))

    if info and not info.get("closed"):
        hours_line = f"Open {clock(info['opens'])}–{clock(info['closes'])} today."
        if info.get("early") and info["early"] < info["opens"]:
            hours_line += f" Early entry from {clock(info['early'])}."
        blocks.append({"type": "note", "text": hours_line})

    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"What should I ride next at {park['name']}?",
            "Which park has the longest waits?",
            f"Best time for {stats['longest']['name']}" if stats.get("longest") else "What time does the park close?",
        ],
        "context": {"park": key, "intent": "park_busy"},
    }


async def answer_longest(keys: list[str], world: dict[str, dict], context: dict) -> dict:
    keys = [k for k in keys if k in world] or MAIN_PARKS
    rides = []
    for key in keys:
        park = world.get(key)
        if not park:
            continue
        for ride in park["rides"]:
            if ride["wait"] is not None and ride["status"] == "OPERATING":
                rides.append({**ride, "park_name": park["name"]})
    rides.sort(key=lambda r: -(r["wait"] or 0))
    if not rides:
        return unknown("No waits are posted right now. The parks may be closed.", context)

    top = rides[0]
    blocks = [bars_block(
        "Longest lines right now",
        [{
            "label": r["name"],
            "value": r["wait"],
            "display": f"{r['wait']} min",
            "sub": r["park_name"],
            "tone": "hot" if r["wait"] >= 60 else ("mid" if r["wait"] >= 30 else "low"),
        } for r in rides[:7]],
    )]
    over_hour = sum(1 for r in rides if r["wait"] >= 60)
    text = f"The longest line right now is {top['name']} at {top['park_name']}, {top['wait']} minutes."
    if over_hour:
        text += f" {plural(over_hour, 'ride')} are at an hour or more."
    if len(keys) == 1:
        text = f"At {world[keys[0]]['name']}: {text[0].lower() + text[1:]}"
    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How busy is {top['park_name']}?",
            "What should I ride next?",
            f"Best time for {top['name']}",
        ],
        "context": {"park": keys[0] if len(keys) == 1 else None, "intent": "longest"},
    }


async def answer_next(keys: list[str], world: dict[str, dict], context: dict) -> dict:
    key = keys[0] if keys else (context.get("park") if context.get("park") in world else None)
    if not key:
        return {
            "text": "Which park are you in right now? I will find the shortest lines there.",
            "blocks": [],
            "suggestions": [f"What should I ride next at {PARKS[k]['name']}?" for k in MAIN_PARKS[:3]],
            "context": {**context, "intent": "next_needs_park"},
        }
    park = await park_view(key, world)
    open_rides = [r for r in park["rides"] if r["wait"] is not None and r["status"] == "OPERATING"]
    open_rides.sort(key=lambda r: (r["wait"], r["name"]))
    if not open_rides:
        state = (park.get("state") or {}).get("state")
        if state == "closed":
            text = f"{park['name']} is closed today."
        elif state == "before":
            text = f"{park['name']} has not opened yet."
        else:
            text = f"{park['name']} is not reporting waits right now."
        return {
            "text": text,
            "blocks": [],
            "suggestions": [f"What time does {park['name']} open?", "Which park is still open?", "How busy is EPCOT?"],
            "context": {"park": key, "intent": "next"},
        }
    now = datetime.now(ET)

    # The park posts a forecast for each ride. A ride is good value when its
    # live wait is well below the usual wait for this hour: 8 min and 20% off.
    deals: list[dict] = []
    has_forecast = False
    for ride in open_rides:
        usual = typical_wait(forecast_profile(ride), now)
        if usual is None or usual <= 0:
            continue
        has_forecast = True
        saving = usual - ride["wait"]
        if saving >= 8 and ride["wait"] <= usual * 0.8:
            deals.append({**ride, "usual": usual, "saving": saving})
    deals.sort(key=lambda r: (-r["saving"], r["wait"], r["name"]))

    if deals:
        picks = deals[:3]
        first = picks[0]
        text = (
            f"At {park['name']}, {first['name']} is the best value right now: "
            f"{first['wait']} min, {first['saving']} below its usual {first['usual']} for this hour."
        )
        if len(picks) > 1:
            rest = ", ".join(
                f"{r['name']} ({r['wait']} min, {r['saving']} below usual)" for r in picks[1:]
            )
            text += f" Also good: {rest}."
        shortest = open_rides[0]
        if shortest["id"] not in {r["id"] for r in picks}:
            text += f" The shortest line is {shortest['name']} at {shortest['wait']} min."
        blocks = [{
            "type": "ranks",
            "title": f"Best value right now at {park['name']}",
            "rows": [{
                "label": r["name"],
                "value": f"{r['wait']} min",
                "sub": f"{r['saving']} below usual ({r['usual']} min)",
                "tone": "low",
            } for r in picks],
        }]
    else:
        picks = open_rides[:3]
        if len(picks) == 1:
            text = f"At {park['name']}, the shortest line is {picks[0]['name']} at {picks[0]['wait']} min."
        else:
            names = ", ".join(f"{r['name']} ({r['wait']} min)" for r in picks[:-1])
            lede = (
                "no ride is running well below its usual wait for this hour"
                if has_forecast else "I have no usual-wait forecast for this hour yet"
            )
            text = (
                f"At {park['name']}, {lede}. "
                f"The shortest lines are {names} and {picks[-1]['name']} ({picks[-1]['wait']} min)."
            )
        blocks = [{
            "type": "ranks",
            "title": f"Shortest lines at {park['name']}",
            "rows": [{
                "label": r["name"],
                "value": f"{r['wait']} min",
                "sub": r["type"].title(),
                "tone": "low",
            } for r in picks],
        }]

    note = (
        "I compare each live wait with the park's forecast for this hour. "
        "I do not know walking distance inside the park."
        if has_forecast else
        "I rank these by the live wait only. I do not know walking distance inside the park."
    )
    blocks.append({"type": "note", "text": note})
    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"Best time for {picks[0]['name']}",
            f"How busy is {park['name']}?",
            "What's closed right now?",
        ],
        "context": {"park": key, "intent": "next"},
    }


async def answer_shortest_world(world: dict[str, dict], context: dict) -> dict:
    rides = []
    for park in world.values():
        for ride in park["rides"]:
            if ride["wait"] is not None and ride["status"] == "OPERATING":
                rides.append({**ride, "park_name": park["name"]})
    rides.sort(key=lambda r: (r["wait"], r["name"]))
    if not rides:
        return unknown("No waits are posted right now. The parks may be closed.", context)
    picks = rides[:4]
    text = (
        f"The shortest wait in Walt Disney World right now is {picks[0]['name']} "
        f"at {picks[0]['park_name']}, {picks[0]['wait']} minutes."
    )
    if len(picks) > 1:
        rest = ", ".join(f"{r['name']} ({r['wait']} min)" for r in picks[1:3])
        text += f" Next: {rest}."
    return {
        "text": text,
        "blocks": [{
            "type": "ranks",
            "title": "Shortest lines right now",
            "rows": [{"label": r["name"], "value": f"{r['wait']} min", "sub": r["park_name"], "tone": "low"} for r in picks],
        }],
        "suggestions": [
            f"How busy is {picks[0]['park_name']}?",
            f"Best time for {picks[0]['name']}",
            "Which park has the longest waits?",
        ],
        "context": {**context, "park": picks[0]["park"], "intent": "shortest"},
    }


async def answer_show(ride: dict, world: dict[str, dict], context: dict) -> dict:
    park_key = ride.get("park") or context.get("park")
    park = None
    if park_key:
        try:
            park = await park_view(park_key, world)
        except DataError:
            park = None
    fresh = next((r for r in (park or {}).get("rides", []) if r["id"] == ride["id"]), ride)
    name = fresh["name"]
    park_name = (park or {}).get("name") or PARKS.get(park_key, {}).get("name", "the parks")
    schedule = parkdata.show_schedule(fresh)
    context_out = {"park": park_key, "ride_id": ride["id"], "ride_name": name, "intent": "show"}

    if not schedule:
        return {
            "text": (
                f"I do not see show times posted for {name} right now. "
                "Times usually go up on the day, and they can change."
            ),
            "blocks": [],
            "suggestions": [f"How busy is {park_name}?", f"What shows are on at {park_name}?", "What should I ride next?"],
            "context": context_out,
        }

    when = "today" if schedule["is_today"] else "on " + schedule["date"].strftime("%a, %b %-d")
    times = schedule["times"]
    blocks: list[dict] = []

    if len(times) == 1 and times[0]["window"]:
        row = times[0]
        text = (
            f"{name} runs {show_clock(row['start'])} to {show_clock(row['end'])} {when}. "
            f"It is at {park_name}."
        )
        rows = [{"label": name, "value": f"{show_clock(row['start'])} – {show_clock(row['end'])}"}]
    else:
        stamps = [show_clock(t["start"]) for t in times]
        listed = ", ".join(stamps[:4])
        if len(stamps) > 4:
            listed += f" and {len(stamps) - 4} more"
        text = f"{name} has {plural(len(stamps), 'show')} {when}: {listed}. It is at {park_name}."
        rows = [{"label": show_clock(t["start"]), "value": "Show"} for t in times[:8]]

    blocks.append({"type": "list", "title": f"Show times — {shorten(name, 40)}", "rows": rows})
    blocks.append({"type": "note", "text": "Times can change. Check My Disney Experience before you go."})

    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How busy is {park_name}?",
            f"What shows are on at {park_name}?",
            "What's closed right now?",
        ],
        "context": context_out,
    }


async def answer_shows(keys: list[str], world: dict[str, dict], context: dict, kind: str | None = None) -> dict:
    keys = [k for k in keys if k in world]
    if not keys:
        home = context.get("park")
        keys = [home] if home in world else [k for k in MAIN_PARKS if k in world]
    if not keys:
        return unknown("I could not load show times right now. Try again in a moment.", context)

    now = datetime.now(ET)
    entries: list[dict] = []
    for key in keys:
        park = world[key]
        for ride in park["rides"]:
            schedule = parkdata.show_schedule(ride)
            if not schedule:
                continue
            times = schedule["times"]
            upcoming = [t for t in times if t["start"] >= now - timedelta(minutes=20)]
            entries.append({
                "park": park,
                "name": ride["name"],
                "next": (upcoming or times)[0]["start"],
                "upcoming": bool(upcoming),
                "window": len(times) == 1 and times[0]["window"],
            })

    if not entries:
        return {
            "text": "No show times are posted right now. They usually go up on the day.",
            "blocks": [],
            "suggestions": [f"How busy is {PARKS[keys[0]]['name']}?", "What's closed right now?", "What should I ride next?"],
            "context": context,
        }

    if kind == "parade":
        wanted = [e for e in entries if "parade" in e["name"].lower() or "cavalcade" in e["name"].lower()]
    elif kind == "fireworks":
        wanted = [e for e in entries if is_fireworks_show(e["name"])]
        if not wanted:
            wanted = [e for e in entries if e["next"].hour >= 18]
    else:
        wanted = []
    if wanted:
        entries = wanted

    timed = [e for e in entries if not e["window"]]
    if len(timed) >= 3:
        entries = timed
    entries.sort(key=lambda e: (
        e["window"],
        not e["upcoming"],
        e["name"].lower().startswith("meet "),
        e["next"],
    ))
    picks = entries[:6]
    first = picks[0]
    noun = "show" if kind is None else ("parade" if kind == "parade" else "fireworks show")

    if len(keys) == 1:
        park_name = PARKS[keys[0]]["name"]
        if first["upcoming"]:
            text = (
                f"{park_name} has {plural(len(entries), noun)} posted today. "
                f"The next is {first['name']} at {show_clock(first['next'])}."
            )
        else:
            last = max(entries, key=lambda e: e["next"])
            text = (
                f"{park_name} has {plural(len(entries), noun)} posted today. "
                f"The last one ran at {show_clock(last['next'])}."
            )
    else:
        park_name = "the parks"
        if first["upcoming"]:
            text = f"The next {noun} is {first['name']} at {first['park']['name']}, {show_clock(first['next'])}."
        else:
            text = "All of today's shows have run. Here is what ran last."
    if first["window"]:
        text = f"{first['name']} runs all afternoon at {park_name}."

    rows = [{
        "label": shorten(e["name"], 44),
        "value": "All day" if e["window"] else show_clock(e["next"]),
        "sub": e["park"]["name"] if len(keys) > 1 else ("Meet and greet" if e["window"] else "Next show"),
    } for e in picks]

    return {
        "text": text,
        "blocks": [
            {"type": "list", "title": f"Shows today — {park_name}", "rows": rows},
            {"type": "note", "text": "Times can change. Check My Disney Experience before you go."},
        ],
        "suggestions": [
            f"How busy is {PARKS[keys[0]]['name']}?" if len(keys) == 1 else "Which park has the longest waits?",
            "What's closed right now?",
            "What should I ride next?",
        ],
        "context": {"park": keys[0] if len(keys) == 1 else context.get("park"), "intent": "shows"},
    }


async def answer_closed(keys: list[str], world: dict[str, dict], context: dict) -> dict:
    keys = [k for k in keys if k in world]
    if not keys:
        keys = [k for k in MAIN_PARKS if k in world]
    if not keys:
        return unknown("I could not load ride status right now. Try again in a moment.", context)

    rows: list[dict] = []
    sentences: list[str] = []
    resolved: dict[str, dict] = {}
    down_total = 0
    closed_total = 0

    for key in keys:
        try:
            park = await park_view(key, world)
        except DataError:
            continue
        resolved[key] = park
        state = park.get("state") or {}
        down = [r for r in park["rides"] if (r.get("status") or "").upper() == "DOWN"]
        # When a park has closed for the night every ride reads CLOSED, so only
        # report closed attractions while the park is still open.
        open_today = state.get("state") == "open"
        shut = [
            r for r in park["rides"]
            if open_today
            and (r.get("status") or "").upper() == "CLOSED"
            and r.get("type") == "ATTRACTION"
            and r.get("wait") is None
        ]
        down_total += len(down)
        closed_total += len(shut)
        for ride in down:
            rows.append({
                "label": ride["name"],
                "value": "Down",
                "sub": park["name"] if len(keys) > 1 else "Temporarily down",
            })
        for ride in shut:
            rows.append({
                "label": ride["name"],
                "value": "Closed",
                "sub": park["name"] if len(keys) > 1 else "Not running today",
            })

        if state.get("state") == "closed":
            sentences.append(f"{park['name']} is closed for today.")
        elif state.get("state") == "before":
            sentences.append(f"{park['name']} has not opened yet.")
        elif down:
            names = ", ".join(r["name"] for r in down[:3])
            extra = "" if len(down) <= 3 else f" and {len(down) - 3} more"
            detail = state.get("detail") if state.get("state") == "open" else ""
            hours = f" is open {detail}" if detail else " is open"
            sentences.append(f"{park['name']}{hours}. Down right now: {names}{extra}.")
        elif len(keys) == 1:
            if shut:
                tail = (
                    f" {plural(len(shut), 'attraction')} are closed for the day."
                    if len(shut) <= 3 else " Some exhibits are also closed for the day."
                )
                sentences.append(f"{park['name']} has no ride down right now.{tail}")
            else:
                sentences.append(f"{park['name']} has every ride running right now.")

    if len(keys) == 1:
        text = " ".join(sentences) or "That park is not reporting ride status right now."
    else:
        if down_total:
            verb = "is" if down_total == 1 else "are"
            text = f"{plural(down_total, 'ride')} {verb} down across the parks right now."
        else:
            text = "No ride is down in the parks right now."
        done = [
            PARKS[k]["name"] for k, park in resolved.items()
            if (park.get("state") or {}).get("state") == "closed"
        ]
        if done:
            text += f" {', '.join(done)} closed for the day."

    rows.sort(key=lambda r: (r["value"] != "Down", r["label"]))
    blocks: list[dict] = []
    if rows:
        blocks.append({"type": "list", "title": "Not running right now", "rows": rows[:8]})
        if len(rows) > 8:
            blocks.append({"type": "note", "text": f"{len(rows) - 8} more are closed today."})
        blocks.append({"type": "note", "text": "A ride can reopen at any time. Ask me again in a few minutes."})
    else:
        blocks.append({"type": "note", "text": "No ride is down right now. Ask me again when you are in the park."})

    focus = keys[0]
    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How busy is {PARKS[focus]['name']}?",
            "What should I ride next?",
            "What time is Fantasmic?",
        ],
        "context": {"park": focus if len(keys) == 1 else context.get("park"), "intent": "closed"},
    }


def restaurant_pool(world: dict[str, dict]) -> list[dict]:
    out = []
    for park in world.values():
        for spot in park.get("restaurants") or []:
            out.append({**spot, "park_name": park["name"]})
    return out


def match_restaurants(text: str, spots: list[dict]) -> list[tuple[float, dict]]:
    """Restaurant names in the text. Only clear matches score 80 or more."""
    low = " " + name_key(text) + " "
    query = set(tokens(text))
    scored: list[tuple[float, dict]] = []
    for spot in spots:
        best = 0.0
        name_tokens = set(tokens(spot["name"]))
        for alias in spot.get("aliases", []):
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                best = max(best, 100 + len(alias))
        if best < 100:
            for alias in spot.get("aliases", []):
                if len(alias) >= 6:
                    ratio = alias_fuzzy(text, alias)
                    if ratio >= 0.82:
                        best = max(best, 70 + ratio * 20)
        if best < 100 and query and name_tokens:
            if name_tokens <= query:
                best = max(best, 92)
            elif query <= name_tokens:
                best = max(best, 88 if len(query) >= 2 else 80)
            else:
                hit = len(query & name_tokens) / len(query)
                if hit >= 0.5 and len(query) >= 2:
                    best = max(best, 55 + hit * 20)
        if best >= 80:
            scored.append((best, spot))
    scored.sort(key=lambda item: -item[0])
    return scored


async def answer_restaurants(keys: list[str], world: dict[str, dict], context: dict, query: str = "") -> dict:
    keys = [k for k in keys if k in world] or [k for k in MAIN_PARKS if k in world]
    if not keys:
        return unknown("I could not load restaurant status right now. Try again in a moment.", context)

    parks: dict[str, dict] = {}
    spots: list[dict] = []
    for key in keys:
        try:
            park = await park_view(key, world)
        except DataError:
            continue
        parks[key] = park
        for spot in park.get("restaurants") or []:
            spots.append({**spot, "park_name": park["name"]})
    if not spots:
        return unknown("That park is not reporting restaurants right now.", context)

    caveat = "I only know open or closed: no hours, menus or reservations."
    named = match_restaurants(query, spots) if query else []

    if named:
        spot = named[0][1]
        park = parks.get(spot["park"]) or {}
        state = (park.get("state") or {}).get("state")
        info = park.get("info") or {}
        is_open = spot["status"] == "OPERATING"
        if state == "closed":
            text = f"{spot['park_name']} is closed today, so {spot['name']} is closed too."
        elif state == "before" and info.get("opens"):
            text = f"{spot['name']} opens with {spot['park_name']} at {clock(info['opens'])}."
        elif is_open:
            text = f"{spot['name']} is open right now, in {spot['park_name']}."
        else:
            text = f"{spot['name']} is closed right now, in {spot['park_name']}."
        return {
            "text": text,
            "blocks": [
                {
                    "type": "hero",
                    "eyebrow": "Restaurant",
                    "value": "Open" if is_open and state not in ("closed", "before") else "Closed",
                    "unit": "",
                    "label": spot["name"],
                    "badge": {
                        "text": "Open now" if is_open and state not in ("closed", "before") else "Not open now",
                        "tone": "low" if is_open and state not in ("closed", "before") else "muted",
                    },
                    "park": spot["park_name"],
                },
                {"type": "note", "text": caveat},
            ],
            "suggestions": [
                "Which restaurants are open?",
                f"How busy is {spot['park_name']}?",
                "What's closed right now?",
            ],
            "context": {"park": spot["park"], "intent": "restaurants"},
        }

    rows: list[dict] = []
    closed_names: list[str] = []
    sentences: list[str] = []
    total = 0
    multi = len(parks) > 1

    for key, park in parks.items():
        state = (park.get("state") or {}).get("state")
        here = park.get("restaurants") or []
        total += len(here)
        info = park.get("info") or {}
        if state == "closed":
            sentences.append(f"{park['name']} is closed today.")
            continue
        if state == "before":
            opens = f" at {clock(info['opens'])}" if info.get("opens") else ""
            sentences.append(f"{park['name']} has not opened yet. Its restaurants open{opens}.")
            continue
        for spot in here:
            if spot["status"] == "OPERATING":
                rows.append({
                    "label": spot["name"],
                    "value": "Open",
                    "sub": park["name"] if multi else "",
                })
            else:
                closed_names.append(spot["name"] + (f" ({park['name']})" if multi else ""))

    if not sentences:
        if multi:
            text = f"{len(rows)} of {total} park restaurants are open right now."
        elif not rows:
            text = f"None of the {total} restaurants reported at {PARKS[keys[0]]['name']} is open right now."
        elif len(rows) == total:
            text = f"All {total} restaurants reported at {PARKS[keys[0]]['name']} are open right now."
        else:
            text = f"{PARKS[keys[0]]['name']} reports {total} restaurants. {len(rows)} are open right now."
    else:
        text = " ".join(sentences)
        if rows:
            text += f" {len(rows)} restaurants are open in the other parks."

    blocks: list[dict] = []
    if rows:
        blocks.append({"type": "list", "title": "Open now", "rows": rows[:8]})
        if len(rows) > 8:
            blocks.append({"type": "note", "text": f"And {len(rows) - 8} more are open."})
    if closed_names:
        listed = ", ".join(closed_names[:6])
        more = "" if len(closed_names) <= 6 else f" and {len(closed_names) - 6} more"
        blocks.append({"type": "note", "text": f"Closed right now: {listed}{more}."})
    blocks.append({"type": "note", "text": caveat})

    focus = keys[0] if len(keys) == 1 else context.get("park")
    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How busy is {PARKS[focus]['name']}?" if focus else "Which park has the longest waits?",
            "What's closed right now?",
            "What should I ride next?",
        ],
        "context": {"park": focus, "intent": "restaurants"},
    }


PASS_STOPWORDS = {
    "pass", "passes", "fast", "fastpass", "fastpasses", "express", "priority", "premier", "lightning",
    "lane", "genie", "plus", "skip", "line", "queue", "reserve", "reservation", "return", "window",
    "time", "times", "multi", "park", "parks", "ticket", "tickets", "get", "buy", "book",
}


def named_for_pass(ride: dict, low: str) -> bool:
    """True when the text really names the ride, not just a pass word."""
    for word in tokens(ride.get("name", "")):
        if len(word) >= 4 and word not in PASS_STOPWORDS:
            if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", low):
                return True
    for alias in ride.get("aliases", []):
        if len(alias) >= 5 and re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
            return True
    return False


def window_label(start: datetime | None, end: datetime | None) -> str:
    if not start:
        return "--"
    if not end:
        return clock(start)
    if start.strftime("%p") == end.strftime("%p"):
        return f"{start.strftime('%-I:%M')}–{end.strftime('%-I:%M %p')}"
    return f"{clock(start)}–{clock(end)}"


def pick_lightning(ride: dict, now: datetime) -> dict | None:
    """The next Lightning Lane window that can still be used today."""
    for key, paid in (("return_time", False), ("paid_return", True)):
        slot = ride.get(key) or {}
        if (slot.get("state") or "").upper() == "FINISHED":
            continue
        start, end = slot.get("start"), slot.get("end")
        if start and end and end > now:
            return {"start": start, "end": end, "paid": paid}
    return None


def lightning_gone(ride: dict) -> bool:
    return any(
        ((ride.get(key) or {}).get("state") or "").upper() == "FINISHED"
        for key in ("return_time", "paid_return")
    )


async def answer_lightning(ride: dict | None, keys: list[str], world: dict[str, dict], context: dict) -> dict:
    now = datetime.now(ET)
    keys = [k for k in keys if k in world] or [k for k in MAIN_PARKS if k in world]
    if not keys:
        return unknown("I could not reach the live park data right now. Try again in a moment.", context)

    if ride:
        park_key = ride.get("park") or context.get("park")
        park = world.get(park_key) or {}
        fresh = next((r for r in park.get("rides") or [] if r["id"] == ride["id"]), ride)
        wait = fresh.get("wait")
        park_name = park.get("name") or PARKS.get(park_key, {}).get("name", "")
        slot = pick_lightning(fresh, now)
        suggestions = [
            f"Best time for {fresh['name']}",
            "Which Lightning Lanes are open now?",
            f"How busy is {park_name}?" if park_name else "Which park has the longest waits?",
        ]

        if not slot:
            if lightning_gone(fresh):
                text = f"Lightning Lane windows for {fresh['name']} are gone for today."
            else:
                text = f"No Lightning Lane window is posted for {fresh['name']} right now."
            if wait is not None:
                text += f" Standby is {wait} minutes."
            return {
                "text": text,
                "blocks": [{"type": "note", "text": "A ride can release more windows later in the day."}],
                "suggestions": suggestions,
                "context": {"ride_id": fresh["id"], "ride_name": fresh["name"], "park": park_key, "intent": "lightning"},
            }

        label = window_label(slot["start"], slot["end"])
        kind = "Premier Pass" if slot["paid"] else "Lightning Lane"
        text = f"The next {kind} window for {fresh['name']} is {label}."
        if wait is not None:
            text += f" Standby is {wait} minutes now."

        minutes_out = int((slot["start"] - now).total_seconds() // 60)
        if minutes_out <= 0:
            when = "That window is open now."
        elif minutes_out < 60:
            when = f"That window starts in {plural(minutes_out, 'minute')}."
        elif minutes_out % 60:
            when = f"That window starts in {minutes_out // 60} h {minutes_out % 60} min."
        else:
            when = f"That window starts in {plural(minutes_out // 60, 'hour')}."

        advice = ""
        if wait is not None:
            if wait >= 45 and minutes_out <= 90:
                advice = "Worth a pass: the line is long and the window is soon."
            elif wait <= 20:
                advice = f"The standby line is only {wait} minutes, so you may not need a pass."
            elif minutes_out > 240:
                advice = "The window is later in the day. Book it early if you want that ride."

        try:
            info = day_info(await park_schedule(park_key))
        except DataError:
            info = None
        if info and info.get("closes") and slot["end"] > info["closes"]:
            advice = (advice + " " if advice else "") + f"It runs past the {clock(info['closes'])} close."

        blocks = [
            {
                "type": "list",
                "title": fresh["name"],
                "rows": [
                    {"label": "Window", "value": label, "sub": "Premier Pass, paid" if slot["paid"] else "Lightning Lane"},
                    {"label": "Standby now", "value": parkdata.minutes_label(wait)},
                ],
            },
            {"type": "note", "text": when + (" " + advice if advice else "")},
        ]
        return {
            "text": text,
            "blocks": blocks,
            "suggestions": suggestions,
            "context": {"ride_id": fresh["id"], "ride_name": fresh["name"], "park": park_key, "intent": "lightning"},
        }

    found: list[tuple[datetime, dict, dict, dict]] = []
    for key in keys:
        park = world[key]
        for spot in park.get("rides") or []:
            slot = pick_lightning(spot, now)
            if slot:
                found.append((slot["start"], spot, slot, park))
    found.sort(key=lambda item: item[0])

    if not found:
        return {
            "text": "No Lightning Lane windows are posted in those parks right now.",
            "blocks": [],
            "suggestions": ["How busy is Magic Kingdom?", "What's closed right now?", "Best time for Space Mountain"],
            "context": {"intent": "lightning"},
        }

    soon = [item for item in found if item[0] <= now + timedelta(hours=2)]
    focus = keys[0] if len(keys) == 1 else None
    text = f"{len(found)} rides have a Lightning Lane window you can still use."
    if soon and len(found) > 1:
        text += f" {len(soon)} are in the next two hours."
    first_start, first_ride, first_slot, first_park = found[0]
    text += f" The soonest is {first_ride['name']} at {window_label(first_slot['start'], first_slot['end'])}."

    rows = [
        {
            "label": spot["name"],
            "value": window_label(slot["start"], slot["end"]),
            "sub": " · ".join(
                part for part in (
                    f"{spot['wait']} min standby" if spot.get("wait") is not None else "",
                    park["name"] if len(keys) > 1 else "",
                    "paid" if slot["paid"] else "",
                ) if part
            ),
        }
        for _, spot, slot, park in found[:8]
    ]
    blocks: list[dict] = [{"type": "list", "title": "Next window by ride", "rows": rows}]
    if len(found) > 8:
        blocks.append({"type": "note", "text": f"{len(found) - 8} more rides have a window today."})
    blocks.append({"type": "note", "text": "Windows come from the parks and change every few minutes. Booking is in My Disney Experience."})

    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"How busy is {PARKS[focus]['name']}?" if focus else "Which park has the longest waits?",
            "What should I ride next?",
            "What's closed right now?",
        ],
        "context": {"park": focus, "intent": "lightning"},
    }


async def answer_hours(keys: list[str], context: dict, day: date | None = None) -> dict:
    keys = keys or MAIN_PARKS
    today = datetime.now(ET).date()
    target = day or today
    other = target != today
    label = day_label(target)
    when = f"on {label}" if other else "today"

    rows = []
    infos: dict[str, dict | None] = {}
    for key in keys:
        try:
            schedule = await park_schedule(key)
        except DataError:
            infos[key] = None
            continue
        info = day_info(schedule, target)
        infos[key] = info
        state = park_state(info)
        if info and not info.get("closed"):
            value = f"{clock(info['opens'])} – {clock(info['closes'])}"
            extra = ""
            if info.get("early") and info["early"] < info["opens"]:
                extra = f" · early entry {clock(info['early'])}"
            sub = state["label"] + extra
        else:
            value = "Closed"
            nxt = (info or {}).get("next_open_date")
            sub = f"Next open {nxt}" if nxt else state["label"]
        rows.append({"label": PARKS[key]["name"], "value": value, "sub": sub})

    if not rows:
        return unknown("I could not load park hours right now. Try again in a moment.", context)

    if len(keys) == 1:
        park = PARKS[keys[0]]
        info = infos.get(keys[0])
        if info and not info.get("closed"):
            text = f"{park['name']} is open {clock(info['opens'])} to {clock(info['closes'])} {when}."
            if info.get("early") and info["early"] < info["opens"]:
                text += f" Early entry starts at {clock(info['early'])}."
            if info.get("extended"):
                text += " " + " ".join(info["extended"]) + "."
        elif info:
            text = f"{park['name']} is closed {when}."
            if info.get("next_open_date"):
                text += f" It next opens on {info['next_open_date']}."
        else:
            text = f"I could not load hours for {park['name']} right now."
    else:
        text = f"Here are the opening hours for the four parks {when}."
        opened = [k for k in keys if infos.get(k) and not infos[k].get("closed")]
        if opened:
            latest = max(opened, key=lambda k: infos[k]["closes"] or datetime.now(ET))
            text = (
                f"The latest close {when} is {PARKS[latest]['name']} at "
                f"{clock(infos[latest]['closes'])}. The four parks are below."
            )

    blocks = [{
        "type": "list",
        "title": f"Park hours — {label}" if other else "Park hours today",
        "rows": rows,
    }]
    return {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"What time does Magic Kingdom close on {label}?" if other else "Which park is open latest?",
            "How busy is Magic Kingdom?",
            "What should I ride next?",
        ],
        "context": {"park": keys[0] if len(keys) == 1 else context.get("park"), "intent": "hours"},
    }


def _plan_end_label(message: str) -> str:
    """A time limit like "until 2 PM" from the guest's words, or ''."""
    match = re.search(
        r"\b(?:until|till|by|before)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b",
        message or "",
        re.IGNORECASE,
    )
    if not match:
        return ""
    hour = int(match.group(1))
    if hour < 1 or hour > 12:
        return ""
    minute = match.group(2)
    suffix = match.group(3).upper()
    return f"{hour}:{minute} {suffix}" if minute else f"{hour} {suffix}"


def _show_next(ride: dict, now: datetime) -> datetime | None:
    """The next posted show time today at or after now, or None."""
    schedule = parkdata.show_schedule(ride)
    if not schedule or not schedule.get("is_today"):
        return None
    for slot in schedule["times"]:
        if slot.get("window"):
            continue
        if slot["start"] >= now - timedelta(minutes=10):
            return slot["start"]
    return None


def _upcoming_shows(park: dict, now: datetime, limit: int = 12) -> list[dict]:
    """Today's shows with a posted time still to come, soonest first."""
    shows: list[dict] = []
    for ride in park["rides"]:
        if (ride.get("type") or "").upper() != "SHOW":
            continue
        next_at = _show_next(ride, now)
        if next_at is None:
            continue
        shows.append({
            "name": ride["name"],
            "next": next_at,
            "fireworks": is_fireworks_show(ride["name"]),
        })
    shows.sort(key=lambda s: (s["next"], s["name"].lower()))
    return shows[:limit]


def _ride_usual(ride: dict, now: datetime) -> int | None:
    """The park's usual wait for this ride at this hour, when a forecast exists."""
    usual = typical_wait(forecast_profile(ride), now)
    return usual if usual and usual > 0 else None


def _deal_saving(wait: int, usual: int | None) -> int:
    """Minutes below the usual wait when a ride is a good deal right now, else 0."""
    if not usual:
        return 0
    saving = usual - wait
    return saving if saving >= 8 and wait <= usual * 0.8 else 0


def _rule_plan(open_rides: list[dict], shows: list[dict], now: datetime, limit: int = 4) -> list[str]:
    """A simple rule order for when AI is off: good-value rides, short waits, then a show."""
    deals = []
    for ride in open_rides:
        saving = _deal_saving(ride["wait"], _ride_usual(ride, now))
        if saving:
            deals.append((-saving, ride["wait"], ride["name"].lower(), ride))
    deals.sort(key=lambda item: item[:3])
    picks = [item[3]["name"] for item in deals[:limit]]
    if len(picks) < limit:
        for ride in sorted(open_rides, key=lambda r: (r["wait"], r["name"].lower())):
            if len(picks) >= limit:
                break
            if ride["name"] not in picks:
                picks.append(ride["name"])
    if shows and shows[0]["name"] not in picks:
        if len(picks) >= limit:
            picks = picks[: limit - 1]
        picks.append(shows[0]["name"])
    return picks[:limit]


async def answer_plan(keys: list[str], context: dict, message: str) -> dict:
    """A short day plan for one park from live waits, closures and show times."""
    key = next((k for k in keys if k in MAIN_PARKS), None)
    if not key and not keys and context.get("park") in MAIN_PARKS:
        key = context["park"]
    if not key:
        return {
            "text": "Which park do you want a plan for?",
            "blocks": [],
            "suggestions": [f"Plan a day at {PARKS[k]['name']}" for k in MAIN_PARKS],
            "context": {**context, "intent": "plan_needs_park"},
        }
    try:
        world = await world_live()
        park = await park_view(key, world)
    except DataError:
        return unknown("I could not reach the park data right now. Try again in a moment.", context)

    now = datetime.now(ET)
    info = park.get("info")
    state = park.get("state") or {}
    open_rides = [
        r for r in park["rides"]
        if (r.get("type") or "").upper() == "ATTRACTION"
        and r.get("status") == "OPERATING"
        and r.get("wait") is not None
    ]
    shows = [s for s in _upcoming_shows(park, now, limit=12) if not s["name"].lower().startswith("meet ")]

    if not open_rides and not shows:
        if state.get("state") == "closed":
            text = f"{park['name']} is closed today, so I cannot build a plan from live waits."
        elif state.get("state") == "before":
            opens = clock(info["opens"]) if info and info.get("opens") else ""
            text = f"{park['name']} has not opened yet" + (f". It opens at {opens}." if opens else ".")
        else:
            text = f"{park['name']} is not reporting waits right now, so I cannot build a plan yet."
        return {
            "text": text,
            "blocks": [],
            "suggestions": [
                f"What time does {park['name']} open?",
                f"How busy is {park['name']}?",
                "What's closed right now?",
            ],
            "context": {"park": key, "intent": "plan"},
        }

    # The rules build the facts. AI only puts real stops in order; rules check them.
    end_label = _plan_end_label(message)
    facts: list[str] = [f"Park: {park['name']}"]
    facts.append(f"Now: {show_clock(now)} on {now.strftime('%A, %b %-d')}")
    if info and not info.get("closed"):
        line = f"Park hours today: {clock(info['opens'])} to {clock(info['closes'])}"
        if info.get("early") and info["early"] < info["opens"]:
            line += f"; early entry from {clock(info['early'])}"
        facts.append(line)
    elif state.get("state") == "open":
        facts.append("Park hours: open now, closing time not posted")
    if end_label:
        facts.append(f"Guest time limit: until {end_label}")

    stops: dict[str, dict] = {}
    for ride in sorted(open_rides, key=lambda r: (r["name"].lower(), r.get("id") or "")):
        usual = _ride_usual(ride, now)
        line = f"{ride['name']} (ride): standby {ride['wait']} min"
        if usual:
            line += f"; usual {usual} min for this hour"
        facts.append(line)
        stops[ride["name"]] = {"kind": "ride", "ride": ride, "usual": usual}
    for show in shows:
        facts.append(f"{show['name']} (show): next show at {show_clock(show['next'])}")
        stops[show["name"]] = {"kind": "show", "next": show["next"]}
    down = [r["name"] for r in park["rides"] if (r.get("status") or "").upper() == "DOWN"]
    if down:
        facts.append("Down right now (do not use): " + ", ".join(down))

    ordered: list[str] | None = None
    used_ai: dict | None = None
    if ai.enabled():
        try:
            ordered = await ai.plan_day(message, facts, list(stops))
        except Exception:
            ordered = None
        ordered = [name for name in (ordered or []) if name in stops] or None
        if ordered:
            used_ai = ai.last_used()
    if not ordered:
        ordered = _rule_plan(open_rides, shows, now)

    rows: list[dict] = []
    steps: list[str] = []
    for name in ordered[:ai.MAX_PLAN_STOPS]:
        stop = stops.get(name)
        if not stop:
            continue
        if stop["kind"] == "show":
            when = show_clock(stop["next"])
            rows.append({"label": name, "value": when, "sub": "Show", "tone": "low"})
            steps.append(f"{name} ({when})")
        else:
            ride = stop["ride"]
            usual = stop.get("usual")
            sub = "Ride"
            savings = _deal_saving(ride["wait"], usual)
            if savings:
                sub = f"Good value · {savings} min below usual"
            elif usual:
                sub = f"Ride · usual {usual} min this hour"
            wait = ride["wait"]
            tone = "low" if wait < 30 else ("mid" if wait < 60 else "hot")
            rows.append({"label": name, "value": f"{wait} min", "sub": sub, "tone": tone})
            steps.append(f"{name} ({wait} min)")

    if not rows:
        return unknown("I could not build a plan right now. Try again in a moment.", context)

    text = f"Here is a plan for {park['name']}" + (f" until {end_label}" if end_label else "") + "."
    text += f" Start with {steps[0]}."
    if len(steps) > 1:
        text += " Then " + ", then ".join(steps[1:3]) + "."
        if len(steps) > 3:
            text += " The card shows the rest."

    blocks: list[dict] = [{
        "type": "ranks",
        "title": f"Your plan — {park['name']}",
        "rows": rows,
    }]
    notes: list[str] = []
    if info and not info.get("closed") and state.get("state") == "open":
        notes.append(f"{park['name']} is open until {clock(info['closes'])}.")
    if used_ai:
        notes.append("AI ordered these stops from live waits and posted show times. Times can change, so check again as you go.")
    else:
        notes.append("Built from live waits and posted show times. Times can change, so check again as you go.")
    blocks.append({"type": "note", "text": " ".join(notes)})

    first_ride = next((name for name in ordered if stops.get(name, {}).get("kind") == "ride"), None)
    reply = {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"Best time for {first_ride}" if first_ride else f"How busy is {park['name']}?",
            f"What should I ride next at {park['name']}?",
            "What's closed right now?",
        ],
        "context": {"park": key, "intent": "plan"},
    }
    if used_ai:
        reply["ai"] = used_ai
    return reply


async def answer_recap(keys: list[str], context: dict, message: str) -> dict:
    """A recap of today across the parks from waits, closures, hours and fireworks."""
    try:
        world = await world_live()
    except DataError:
        return unknown("I could not reach the park data right now. Try again in a moment.", context)
    scope = [k for k in keys if k in world] or [k for k in MAIN_PARKS if k in world]
    parks: list[dict] = []
    for key in scope:
        try:
            parks.append(await park_view(key, world))
        except DataError:
            continue
    if not parks:
        return unknown("I could not load the parks right now. Try again in a moment.", context)

    now = datetime.now(ET)
    with_waits = [p for p in parks if p["stats"].get("median") is not None]
    with_waits.sort(
        key=lambda p: (
            -(p["stats"].get("median") or 0),
            -(p["stats"].get("top_average") or 0),
            p["name"].lower(),
        )
    )
    busiest = with_waits[0] if with_waits else None

    longest: list[dict] = []
    down: list[dict] = []
    fires: list[dict] = []
    for park in parks:
        for ride in park["rides"]:
            if (
                (ride.get("type") or "").upper() == "ATTRACTION"
                and ride.get("wait") is not None
                and ride.get("status") == "OPERATING"
            ):
                longest.append({**ride, "park_name": park["name"]})
            if (ride.get("status") or "").upper() == "DOWN":
                down.append({**ride, "park_name": park["name"]})
        for show in _upcoming_shows(park, now, limit=20):
            if show.get("fireworks") and not any(f["park_name"] == park["name"] for f in fires):
                fires.append({**show, "park_name": park["name"]})
    longest.sort(key=lambda r: (-(r["wait"] or 0), r["name"].lower()))
    fires.sort(key=lambda s: (s["next"], s["name"].lower()))

    facts: list[str] = [f"Now: {show_clock(now)} on {now.strftime('%A, %b %-d')}"]
    for park in sorted(parks, key=lambda p: p["name"].lower()):
        state = park.get("state") or {}
        info = park.get("info") or {}
        line = f"{park['name']}: {state.get('label') or 'status unknown'}"
        if info and not info.get("closed"):
            line += f", hours {clock(info['opens'])} to {clock(info['closes'])}"
        fire = next((f for f in fires if f["park_name"] == park["name"]), None)
        if fire:
            line += f", {fire['name']} at {show_clock(fire['next'])}"
        stats = park["stats"]
        if stats.get("median") is not None:
            line += f", median wait {stats['median']} min, {plural(stats['open_count'], 'ride')} open"
        facts.append(line)
    if busiest:
        facts.append(f"Busiest park: {busiest['name']} (median wait {busiest['stats']['median']} min)")
    for ride in longest[:5]:
        facts.append(f"Long line: {ride['name']} at {ride['park_name']}, {ride['wait']} min")
    if down:
        names = ", ".join(f"{r['name']} ({r['park_name']})" for r in down[:6])
        extra = "" if len(down) <= 6 else f", and {len(down) - 6} more"
        facts.append(f"Down right now: {names}{extra}")
    elif with_waits:
        facts.append("No ride is down right now.")

    lines: list[str] | None = None
    used_ai: dict | None = None
    if ai.enabled():
        try:
            lines = await ai.write_recap(message, facts)
        except Exception:
            lines = None
        if lines:
            used_ai = ai.last_used()

    parts: list[str] = []
    if len(parks) == 1:
        park = parks[0]
        state = park.get("state") or {}
        if park["stats"].get("median") is not None:
            parts.append(f"{park['name']} is at a median wait of {park['stats']['median']} minutes right now.")
        elif state.get("state") == "closed":
            parts.append(f"{park['name']} is closed for today.")
        else:
            parts.append(f"{park['name']} is not reporting waits right now. {state.get('label', '')}".strip())
    elif busiest:
        parts.append(
            f"{busiest['name']} is the busiest park right now, "
            f"with a median wait of {busiest['stats']['median']} minutes."
        )
        others = with_waits[1:3]
        if others:
            parts.append("Next: " + ", ".join(f"{p['name']} ({p['stats']['median']} min)" for p in others) + ".")
    else:
        parts.append("No park is reporting waits right now.")
    if longest:
        top = longest[0]
        parts.append(f"The longest line is {top['name']} at {top['park_name']}, {top['wait']} minutes.")
    if down:
        names = ", ".join(r["name"] for r in down[:3])
        extra = "" if len(down) <= 3 else f" and {len(down) - 3} more"
        parts.append(f"{plural(len(down), 'ride')} down right now: {names}{extra}.")
    elif with_waits:
        parts.append("No rides are down right now.")
    for fire in fires:
        parts.append(f"{fire['name']} is at {show_clock(fire['next'])} at {fire['park_name']}.")
    closed = [p["name"] for p in parks if (p.get("state") or {}).get("state") == "closed"]
    if closed and len(parks) > 1:
        parts.append(f"{', '.join(closed)} closed for the day.")

    text = " ".join(lines) if used_ai else " ".join(parts)

    blocks: list[dict] = []
    if longest:
        blocks.append(bars_block(
            "Longest lines right now",
            [{
                "label": r["name"],
                "value": r["wait"],
                "display": f"{r['wait']} min",
                "sub": r["park_name"],
                "tone": "hot" if r["wait"] >= 60 else ("mid" if r["wait"] >= 30 else "low"),
            } for r in longest[:5]],
        ))

    park_rows: list[dict] = []
    for park in sorted(
        parks,
        key=lambda p: (p["stats"].get("median") is None, -(p["stats"].get("median") or 0), p["name"].lower()),
    ):
        stats = park["stats"]
        state = park.get("state") or {}
        info = park.get("info") or {}
        bits: list[str] = []
        if info and not info.get("closed"):
            bits.append(f"Open {clock(info['opens'])}–{clock(info['closes'])}")
        if state.get("label") and state.get("state") != "open":
            bits.append(state["label"])
        fire = next((f for f in fires if f["park_name"] == park["name"]), None)
        if fire:
            bits.append(f"Fireworks {show_clock(fire['next'])}")
        down_here = sum(1 for r in park["rides"] if (r.get("status") or "").upper() == "DOWN")
        if down_here:
            bits.append(f"{down_here} down")
        value = (
            f"{stats['median']} min median"
            if stats.get("median") is not None
            else (state.get("label") or "No waits")
        )
        park_rows.append({"label": park["name"], "value": value, "sub": " · ".join(bits)})
    blocks.append({
        "type": "list",
        "title": f"{parks[0]['name']} right now" if len(parks) == 1 else "Parks right now",
        "rows": park_rows,
    })
    if down:
        blocks.append({
            "type": "list",
            "title": "Down right now",
            "rows": [{"label": r["name"], "value": "Down", "sub": r["park_name"]} for r in down[:8]],
        })
    blocks.append({
        "type": "note",
        "text": f"Live waits as of {show_clock(now)}. Waits change fast, so ask again for a fresh look.",
    })

    focus_park = busiest if len(parks) > 1 and busiest else parks[0]
    focus = focus_park.get("key") or scope[0]
    focus_name = focus_park.get("name") or PARKS.get(scope[0], {}).get("name", "the parks")
    reply = {
        "text": text,
        "blocks": blocks,
        "suggestions": [
            f"Plan a day at {focus_name}",
            "What's closed right now?",
            f"Best time for {longest[0]['name']}" if longest else "What should I ride next?",
        ],
        "context": {"park": focus, "intent": "recap"},
    }
    if used_ai:
        reply["ai"] = used_ai
    return reply


def unknown(message: str, context: dict, suggestions: list[str] | None = None) -> dict:
    return {
        "text": message,
        "blocks": [],
        "suggestions": suggestions or list(SHOW_FALLBACKS),
        "context": context,
    }


def _no_match(message: str, context: dict, suggestions: list[str] | None = None) -> dict:
    """A reply the rules could not match. respond() may send these to the AI fallback."""
    reply = unknown(message, context, suggestions)
    reply["_unmatched"] = True
    return reply


def _match_line(names: list[str]) -> str:
    """The short question for a ride list, in the order of the buttons."""
    if len(names) == 1:
        return f"Did you mean {names[0]}?"
    listed = ", ".join(names[:-1]) + f" or {names[-1]}"
    return f"I found more than one match: {listed}. Which one do you mean?"


def greeting() -> dict:
    return {
        "text": (
            "Hi, I'm Mickey. Ask me about a live wait, the best time to ride, park hours, "
            "show times, or which rides are closed right now."
        ),
        "blocks": [],
        "suggestions": [
            "How long is the wait for Space Mountain?",
            "What time is Fantasmic?",
            "What's closed right now?",
        ],
        "context": {},
    }


# ---------------------------------------------------------------- routing


async def _answer(message: str, context: dict | None = None) -> dict:
    context = dict(context or {})
    raw = (message or "").strip()
    if not raw:
        return unknown("Ask me about a ride, a park or your next move.", context)
    if len(raw) > 500:
        raw = raw[:500]

    low = topic_key(raw)
    words = set(re.findall(r"[a-z0-9']+", low))

    if re.fullmatch(r"(hi|hello|hey|yo|hiya|good morning|good afternoon|good evening|howdy)[!. ]*", low):
        return greeting()
    if low in ("help", "what can you do", "what do you do", "how do i use this", "how does this work"):
        return {
            "text": (
                "I read live waits and park hours for Walt Disney World. I can show a ride's wait, "
                "compare two rides, the best time to ride, Lightning Lane windows, show and parade times, rides that "
                "are down, which restaurants are open, and which park is busiest. You can type or tap the mic."
            ),
            "blocks": [],
            "suggestions": [
                "What's closed right now?",
                "What time is Fantasmic?",
                "Which park has the longest waits today?",
            ],
            "context": context,
        }
    if re.fullmatch(r"(thanks|thank you|thx|ty|cheers|appreciate it)[!. ]*", low):
        return {
            "text": "Anytime. Have a great day in the parks.",
            "blocks": [],
            "suggestions": ["Longest waits right now", "Best time for Flight of Passage"],
            "context": context,
        }

    off = off_topic(low, context)
    if off:
        return off

    parks = detect_parks(raw)
    day = parse_day(raw)
    try:
        pool = await ride_pool()
    except DataError:
        return unknown("I cannot reach the park data right now. Check the signal and ask again.", context)
    scored = score_rides(raw, pool)
    rides = [item for _, item in scored[:4]]
    unsure = unsure_match(scored)
    if unsure and parks:
        # "space at epcot": a named park settles an unsure match.
        in_park = [(score, item) for score, item in scored if item.get("park") in parks]
        if in_park:
            scored = in_park
            rides = [item for _, item in scored[:4]]
            unsure = unsure_match(scored)

    if not rides and context.get("ride_id") and re.search(r"\b(it|that|this|again|same)\b", low):
        rides = [r for r in pool if r["id"] == context["ride_id"]]
        unsure = False

    named_show = night_show(raw)
    if named_show:
        rides = [named_show_ride(named_show, pool)]
        unsure = False

    compared = find_compare_rides(raw, pool)
    if compared:
        world = await world_live()
        return await answer_compare_rides(compared, world, context)

    if unsure and rides:
        # Try AI first (respond calls it for _no_match). If AI is off or also
        # unsure, the guest gets this short list of rides to pick from.
        names = [r["name"] for r in rides[:3]]
        reply = _no_match(
            _match_line(names),
            {**context, "intent": "ambiguous"},
            names[:3],
        )
        reply["_choices"] = names[:3]
        return reply

    if len(rides) > 1 and rides[0].get("name") and rides[1].get("name"):
        top_score = rides[0]
        # Only ask for clarity when the names are genuinely close.
        first_tokens = set(tokens(top_score["name"], drop=PARK_STOPWORDS))
        second_tokens = set(tokens(rides[1]["name"], drop=PARK_STOPWORDS))
        if first_tokens and second_tokens and len(first_tokens ^ second_tokens) <= 2:
            names = [r["name"] for r in rides[:3]]
            return {
                "text": _match_line(names),
                "blocks": [],
                "suggestions": names[:3],
                "context": {**context, "intent": "ambiguous"},
            }

    ride = rides[0] if rides else None
    wants_best = any(w in low for w in BEST_WORDS)
    has_hours_word = any(
        re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) for w in HOURS_WORDS
    )
    wants_hours = has_hours_word or "what time" in low
    # "Space Mountain close", "Space Mountain hours", "when does it open".
    # Plain "is Space Mountain open" still asks for the ride's status and wait.
    ride_hours = any(
        re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low)
        for w in HOURS_WORDS
        if w not in ("open", "opens")
    ) or (
        bool(re.search(r"(?<![a-z])(open|opens)(?![a-z])", low))
        and ("what time" in low or bool(re.search(r"\bwhen\b", low)))
    )
    wants_short = any(w in low for w in SHORTEST_WORDS)
    wants_long = any(w in low for w in LONGEST_WORDS)
    which_park = "which park" in low or "what park" in low
    wants_show = bool(re.search(SHOW_WORDS, low)) and "show me" not in low
    # "lunch" alone is a weak food clue: "which ride after lunch?" is a ride question.
    strong_food = bool(re.search(FOOD_STRONG, low))
    asks_ride = any(w in words for w in ("ride", "rides", "queue", "queues", "line", "lines"))
    wants_food = strong_food or (
        bool(re.search(FOOD_WORDS, low)) and not ride and not asks_ride
    )
    wants_lightning = bool(re.search(LIGHTNING_WORDS, low)) and not re.search(LIGHTNING_VERB, low)
    wants_closed = bool(re.search(CLOSED_WORDS, low))
    show_kind = (
        "parade" if re.search(r"\b(parades?|cavalcade)\b", low)
        else "fireworks" if "firework" in low or named_show
        else None
    )

    wants_recap = (
        bool(RECAP_WORDS.search(low))
        and not ride
        and not (wants_lightning or wants_closed or wants_food)
    )
    wants_plan = (
        bool(PLAN_WORDS.search(low))
        or (not ride and bool(parks or "day" in words) and bool(PLAN_CUES.search(low)))
    ) and not (wants_lightning or wants_closed or wants_food)
    if wants_recap:
        return await answer_recap(parks, context, raw)
    if wants_plan:
        return await answer_plan(parks, context, raw)

    try:
        # A pass question comes first: "reservation" and "pass" also appear in ticket talk.
        if wants_lightning:
            world = await world_live()
            focus = ride if ride and named_for_pass(ride, low) else None
            return await answer_lightning(focus, parks, world, context)

        # Ride closing times follow the park: "what time does Space Mountain close".
        if ride and ride_hours and ride.get("type") != "SHOW":
            park_key = ride.get("park")
            reply = await answer_hours([park_key] if park_key else parks, context, day)
            park_name = (PARKS.get(park_key or "") or {}).get("name")
            if park_name and reply.get("blocks"):
                reply["text"] += f" Ride hours at {park_name} follow the park."
                reply["blocks"][0]["title"] = f"Park hours — {ride['name']}"
            return reply

        # A restaurant name in the text is a better clue than a fuzzy ride guess.
        if wants_food or not ride or wants_hours or wants_closed:
            world = None
            try:
                world = await world_live()
                named = match_restaurants(raw, restaurant_pool(world))
            except DataError:
                named = []
            if world and (wants_food or (named and (named[0][0] >= 100 or not ride))):
                return await answer_restaurants(parks, world, context, raw)
            if wants_food and not world:
                return unknown("I could not reach the park data right now. Try again in a moment.", context)

        if ride and wants_best and ride.get("type") != "SHOW":
            world = await world_live()
            return await answer_ride_best(ride, world, context, day)

        # Waits for another day are not posted, so answer with the usual pattern.
        if ride and day and day != datetime.now(ET).date() and ride.get("type") != "SHOW":
            world = await world_live()
            return await answer_ride_best(ride, world, context, day)

        if ride and (ride.get("type") == "SHOW" or wants_show):
            # A show in another park is not the answer, and neither is a show
            # of the wrong kind (a parade question should get a parade).
            wrong_park = bool(parks) and ride.get("park") not in parks
            name_low = ride["name"].lower()
            wrong_kind = bool(show_kind) and not (
                any(word in name_low for word in ("parade", "cavalcade"))
                if show_kind == "parade"
                else is_fireworks_show(name_low)
            )
            if wrong_park or wrong_kind:
                ride = None
            else:
                world = await world_live()
                return await answer_show(ride, world, context)

        if ride and not (wants_hours and parks):
            world = await world_live()
            return await answer_ride_wait(ride, world, context)

        if wants_closed:
            world = await world_live()
            return await answer_closed(parks, world, context)

        if wants_show:
            world = await world_live()
            return await answer_shows(parks, world, context, show_kind)

        if day:
            return await answer_hours(parks, context, day)

        if len(parks) >= 2:
            world = await world_live()
            return await answer_compare_parks(parks[:2], world, context)

        if which_park and (wants_long or any(w in low for w in COMPARE_WORDS) or not ride):
            world = await world_live()
            return await answer_compare_parks(MAIN_PARKS, world, context)

        if wants_hours and (parks or "park" in low):
            return await answer_hours(parks, context)

        if parks and wants_long:
            world = await world_live()
            return await answer_longest(parks[:1], world, context)

        if parks and wants_short:
            world = await world_live()
            return await answer_next(parks[:1], world, context)

        if parks:
            world = await world_live()
            return await answer_park_busy(parks[0], world, context)

        if wants_long:
            world = await world_live()
            return await answer_longest([], world, context)

        if wants_short or (wants_best and "ride" in words):
            world = await world_live()
            if "which ride" in low or (wants_best and "ride" in words):
                return await answer_shortest_world(world, context)
            return await answer_next([], world, context)

        if wants_hours:
            return await answer_hours([], context)

        if ride:
            world = await world_live()
            return await answer_ride_wait(ride, world, context)

    except DataError:
        return unknown("The live park data did not load. Wait a minute and ask again.", context)

    if "wait" in words or "ride" in words:
        return _no_match(
            "I could not match that ride. Which attraction do you mean?",
            context,
            [
                "How long is the wait for Dumbo?",
                "How long is the wait for Space Mountain?",
                "How long is the wait for Flight of Passage?",
            ],
        )

    return _no_match(
        "I can help with live waits, the best time to ride, park hours, show times and closed rides. "
        "Try asking about one ride or one park, or tap one of these.",
        context,
    )


def ai_catalog(pool: list[dict]) -> dict:
    """Ride and show names, plus parks, for the AI fallback prompt."""
    entries: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for ride in pool:
        name = (ride.get("name") or "").strip()
        park = ride.get("park")
        if not name or park not in PARKS:
            continue
        kind = "SHOW" if (ride.get("type") or "").upper() == "SHOW" else "ATTRACTION"
        key = (park, parkdata.name_key(name))
        if key in seen:
            continue
        seen.add(key)
        entries.append({"name": name, "park": park, "type": kind})
    for _phrase, park, name in NIGHT_SHOWS:
        key = (park, parkdata.name_key(name))
        if key in seen:
            continue
        seen.add(key)
        entries.append({"name": name, "park": park, "type": "SHOW"})
    return {
        "rides": entries,
        "parks": [{"key": key, "name": info["name"]} for key, info in PARKS.items()],
    }


async def _ai_fallback(message: str, context: dict | None, original: dict) -> dict:
    """Ask the AI service to sort an unmatched question, then run the rules again.

    When it cannot pick one ride, it can still rank the ride buttons we show.
    """
    context = context or {}
    try:
        pool = await ride_pool()
    except DataError:
        return original
    catalog = ai_catalog(pool)
    question = None
    try:
        question = await ai.parse_question(message, context, catalog)
    except Exception:
        question = None
    if question:
        try:
            retry = await _answer(question, context)
        except Exception:
            retry = None
        if retry and not retry.pop("_unmatched", False):
            info = ai.last_used()
            if info:
                retry["ai"] = info
            return retry

    choices = [name for name in (original.get("_choices") or []) if isinstance(name, str)]
    if len(choices) >= 2:
        try:
            ranked = await ai.rank_candidates(message, context, choices)
        except Exception:
            ranked = None
        if ranked:
            order = [name for name in ranked if name in choices]
            order += [name for name in choices if name not in order]
            order = order[:3]
            info = ai.last_used()
            updated = dict(original)
            updated["suggestions"] = order
            updated["text"] = _match_line(order)
            if info:
                updated["ai"] = info
            return updated
    return original


async def respond(message: str, context: dict | None = None) -> dict:
    """Answer a question, then label how old the waits behind it are."""
    parkdata.reset_status()
    reply = await _answer(message, context)
    if reply.pop("_unmatched", False) and ai.enabled():
        reply = await _ai_fallback(message, context, reply)
    reply.pop("_choices", None)
    status = parkdata.request_status()
    if status:
        reply["data"] = status
    return reply
