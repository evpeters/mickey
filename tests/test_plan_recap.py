"""Checks for AI button ranking, the AI phrase cache, the daily plan and the daily recap."""

import asyncio
import json
import os
import unittest
from datetime import date, datetime
from unittest import mock
from unittest.mock import AsyncMock

import ai
import answers


def ride(ride_id: str, name: str, park: str, wait: int | None = 30, status: str = "OPERATING", showtimes: list | None = None) -> dict:
    return {
        "id": ride_id,
        "name": name,
        "park": park,
        "type": "SHOW" if showtimes is not None else "ATTRACTION",
        "status": status,
        "wait": wait,
        "showtimes": showtimes or [],
        "aliases": sorted(answers.parkdata.aliases_for(name)),
    }


TODAY = datetime.now(answers.ET).date()


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(TODAY.year, TODAY.month, TODAY.day, hour, minute, tzinfo=answers.ET)


def showtime(hour: int = 23, minute: int = 59) -> list[dict]:
    start = at(hour, minute).isoformat()
    end = (at(hour, minute)).isoformat()
    return [{"startTime": start, "endTime": end, "type": "SHOW"}]


def info(opens: int = 9, closes: int = 23, closed: bool = False) -> dict:
    return {
        "closed": closed,
        "opens": None if closed else at(opens),
        "closes": None if closed else at(closes),
        "early": None,
    }


def park_entry(key: str, name: str, rides: list[dict], median, open_count: int, state: str = "open") -> dict:
    if state == "closed":
        info_obj = info(closed=True)
    else:
        info_obj = info()
    return {
        "key": key,
        "name": name,
        "rides": rides,
        "restaurants": [],
        "stats": {
            "median": median,
            "open_count": open_count,
            "longest": None,
            "shortest": None,
            "top_average": median,
        },
        "info": info_obj,
        "state": {
            "state": state,
            "label": "Closed today" if state == "closed" else "Open now",
            "detail": "" if state == "closed" else "until 11:00 PM",
        },
    }


THUNDER = ride("btm", "Big Thunder Mountain Railroad", "mk", 10)
BUZZ = ride("buzz", "Buzz Lightyear's Space Ranger Spin", "mk", 15)
SPACE = ride("sm", "Space Mountain", "mk", 25)
MINE = ride("mine", "Seven Dwarfs Mine Train", "mk", 75)
DOWN = ride("hm", "Haunted Mansion", "mk", None, status="DOWN")
FIREWORKS = ride("fw", "Test Fireworks", "mk", None, showtimes=showtime())
MISSION = ride("ms", "Mission: SPACE", "epcot", 60)
EARTH = ride("se", "Spaceship Earth", "epcot", 15)
CLOSED_RIDE = ride("closed", "Closed Ride", "ak", None, status="CLOSED")

POOL = [THUNDER, BUZZ, SPACE, MINE, DOWN, FIREWORKS, MISSION, EARTH, CLOSED_RIDE]
WORLD = {
    "mk": park_entry(
        "mk", "Magic Kingdom", [THUNDER, BUZZ, SPACE, MINE, DOWN, FIREWORKS], 45, 4
    ),
    "epcot": park_entry("epcot", "EPCOT", [MISSION, EARTH], 25, 2),
    "ak": park_entry("ak", "Animal Kingdom", [CLOSED_RIDE], None, 0, state="closed"),
}

CATALOG = {
    "rides": [
        {"name": "Space Mountain", "park": "mk", "type": "ATTRACTION"},
        {"name": "Mission: SPACE", "park": "epcot", "type": "ATTRACTION"},
        {"name": "Test Fireworks", "park": "mk", "type": "SHOW"},
    ],
    "parks": [
        {"key": "mk", "name": "Magic Kingdom"},
        {"key": "epcot", "name": "EPCOT"},
        {"key": "ak", "name": "Animal Kingdom"},
    ],
}
PARSE_DAY = date(2026, 12, 22)


def parse_reply(**overrides) -> dict:
    raw = {"intent": "none", "rides": [], "parks": [], "day": "none", "show_kind": "none"}
    raw.update(overrides)
    return raw


class ParseIntentTests(unittest.TestCase):
    def test_plan_and_recap_intents_become_rule_questions(self):
        self.assertEqual(
            ai.question_from_parse(parse_reply(intent="plan", parks=["mk"]), CATALOG, today=PARSE_DAY),
            "Make a day plan for Magic Kingdom?",
        )
        self.assertEqual(
            ai.question_from_parse(parse_reply(intent="plan"), CATALOG, today=PARSE_DAY),
            "Make a day plan",
        )
        self.assertEqual(
            ai.question_from_parse(parse_reply(intent="recap"), CATALOG, today=PARSE_DAY),
            "How does today look?",
        )
        self.assertEqual(
            ai.question_from_parse(parse_reply(intent="recap", parks=["epcot"]), CATALOG, today=PARSE_DAY),
            "How does today look at EPCOT?",
        )
        self.assertIn("plan", ai.SYSTEM_PROMPT)
        self.assertIn("recap", ai.SYSTEM_PROMPT)


class CacheTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()
        FakeClient.calls = []
        FakeClient.error = None
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(
            os.environ,
            {"GROQ_API_KEY": "groq-key", "GEMINI_API_KEY": "", "GEMINI_MODEL": ""},
        )
        env.start()
        self.addCleanup(env.stop)

    def test_same_question_uses_the_cache_once(self):
        body = json.dumps(parse_reply(intent="ride_wait", rides=["Space Mountain"]))
        FakeClient.response = FakeResponse(200, {"choices": [{"message": {"content": body}}]})
        first = asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
        second = asyncio.run(ai.parse_question("That rocket ride", {}, CATALOG, today=PARSE_DAY))
        self.assertEqual(first, second)
        self.assertEqual(len(FakeClient.calls), 1)

    def test_context_and_model_are_part_of_the_key(self):
        body = json.dumps(parse_reply(intent="ride_wait", rides=["Space Mountain"]))
        FakeClient.response = FakeResponse(200, {"choices": [{"message": {"content": body}}]})
        asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
        asyncio.run(ai.parse_question("that rocket ride", {"park": "mk"}, CATALOG, today=PARSE_DAY))
        self.assertEqual(len(FakeClient.calls), 2)
        with mock.patch.dict(os.environ, {"GROQ_MODEL": "openai/gpt-oss-120b"}):
            asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
        self.assertEqual(len(FakeClient.calls), 3)

    def test_failed_reply_is_not_cached(self):
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value="not json")) as ask:
            asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
            asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
        self.assertEqual(ask.await_count, 2)

    def test_clear_cache_makes_the_next_call_fresh(self):
        body = json.dumps(parse_reply(intent="ride_wait", rides=["Space Mountain"]))
        FakeClient.response = FakeResponse(200, {"choices": [{"message": {"content": body}}]})
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=body)) as ask:
            asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
            ai.clear_cache()
            asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=PARSE_DAY))
        self.assertEqual(ask.await_count, 2)


class FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class FakeClient:
    response: FakeResponse | None = None
    error: Exception | None = None
    calls: list[dict] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, json=None):
        FakeClient.calls.append({"url": url, "headers": headers or {}, "json": json or {}})
        if FakeClient.error:
            raise FakeClient.error
        return FakeClient.response


class AiPhraseTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()
        env = mock.patch.dict(
            os.environ,
            {"GROQ_API_KEY": "groq-key", "GEMINI_API_KEY": "", "GROQ_MODEL": ""},
        )
        env.start()
        self.addCleanup(env.stop)

    def test_rank_candidates_keeps_only_real_names_in_order(self):
        reply = json.dumps({"ranked": ["Mission: SPACE", "space mountain", "Moon Ride", "Space Mountain"]})
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=reply)) as ask:
            ranked = asyncio.run(
                ai.rank_candidates("space", {}, ["Space Mountain", "Mission: SPACE"])
            )
        self.assertEqual(ranked, ["Mission: SPACE", "Space Mountain"])
        payload = ask.await_args.args[0]
        self.assertEqual(payload["messages"][0]["content"], ai.RANK_PROMPT)
        self.assertEqual(payload["response_format"]["json_schema"]["schema"], ai.RANK_SCHEMA)
        self.assertIn("Space Mountain", payload["messages"][1]["content"])

    def test_rank_candidates_without_a_usable_name_returns_none(self):
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=json.dumps({"ranked": ["Moon Ride"]}))):
            ranked = asyncio.run(
                ai.rank_candidates("space", {}, ["Space Mountain", "Mission: SPACE"])
            )
        self.assertIsNone(ranked)

    def test_rank_candidates_needs_two_names(self):
        with mock.patch.object(ai, "_ask_groq", AsyncMock()) as ask:
            ranked = asyncio.run(ai.rank_candidates("space", {}, ["Space Mountain"]))
        self.assertIsNone(ranked)
        ask.assert_not_awaited()

    def test_plan_day_keeps_real_stops_and_caps_six(self):
        names = [
            "One", "Two", "Three", "Four", "Five", "Six", "Seven",
        ]
        reply = json.dumps({"stops": ["two", "Moon Ride", "TWO", "Three", "Four", "Five", "Six", "Seven", "One"]})
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=reply)) as ask:
            stops = asyncio.run(ai.plan_day("plan our day", ["Park: Test"], names))
        self.assertEqual(stops, ["Two", "Three", "Four", "Five", "Six", "Seven"])
        payload = ask.await_args.args[0]
        self.assertEqual(payload["messages"][0]["content"], ai.PLAN_PROMPT)
        self.assertEqual(payload["response_format"]["json_schema"]["schema"], ai.PLAN_SCHEMA)

    def test_plan_day_without_stops_returns_none(self):
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=json.dumps({"stops": []}))):
            stops = asyncio.run(ai.plan_day("plan our day", ["Park: Test"], ["Space Mountain"]))
        self.assertIsNone(stops)

    def test_recap_keeps_short_clean_lines_and_caps_five(self):
        reply = json.dumps({"lines": [" First  line. ", "", 5, "Two.", "Three.", "Four.", "Five.", "Six."]})
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=reply)) as ask:
            lines = asyncio.run(ai.write_recap("how does today look", ["Park: Test"]))
        self.assertEqual(lines, ["First line.", "Two.", "Three.", "Four.", "Five."])
        payload = ask.await_args.args[0]
        self.assertEqual(payload["messages"][0]["content"], ai.RECAP_PROMPT)
        self.assertEqual(payload["response_format"]["json_schema"]["schema"], ai.RECAP_SCHEMA)

    def test_recap_without_lines_returns_none(self):
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=json.dumps({"lines": ["", "   "]}))):
            lines = asyncio.run(ai.write_recap("how does today look", ["Park: Test"]))
        self.assertIsNone(lines)


class GroundTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()
        async def pool():
            return POOL

        async def live():
            return WORLD

        for name, fn in (("ride_pool", pool), ("world_live", live)):
            patcher = mock.patch.object(answers, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(
            os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": "", "GEMINI_MODEL": ""}
        )
        env.start()
        self.addCleanup(env.stop)

    def use_key(self) -> None:
        patcher = mock.patch.dict(
            os.environ, {"GROQ_API_KEY": "groq-key", "GEMINI_API_KEY": "", "GEMINI_MODEL": ""}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # ---- AI ranked buttons -------------------------------------------

    def test_ai_reorders_the_unsure_ride_buttons_when_it_cannot_pick_one(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock(return_value=None)):
            with mock.patch.object(
                ai,
                "rank_candidates",
                AsyncMock(return_value=["Mission: SPACE", "Space Mountain"]),
            ) as rank:
                reply = asyncio.run(answers.respond("space", {}))
        rank.assert_awaited_once()
        self.assertEqual(
            reply["suggestions"],
            ["Mission: SPACE", "Space Mountain", "Buzz Lightyear's Space Ranger Spin"],
        )
        self.assertEqual(
            reply["text"],
            "I found more than one match: Mission: SPACE, Space Mountain or "
            "Buzz Lightyear's Space Ranger Spin. Which one do you mean?",
        )
        self.assertEqual(reply["ai"], {"provider": "groq", "model": "openai/gpt-oss-20b"})
        self.assertNotIn("_choices", reply)
        self.assertNotIn("_unmatched", reply)

    def test_ranking_failure_keeps_the_score_order_and_no_ai_note(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock(return_value=None)):
            with mock.patch.object(ai, "rank_candidates", AsyncMock(return_value=None)):
                reply = asyncio.run(answers.respond("space", {}))
        self.assertEqual(
            reply["suggestions"],
            ["Space Mountain", "Mission: SPACE", "Buzz Lightyear's Space Ranger Spin"],
        )
        self.assertNotIn("ai", reply)
        self.assertNotIn("_choices", reply)

    def test_parse_failure_still_ranks_the_buttons(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock(side_effect=RuntimeError("boom"))):
            with mock.patch.object(
                ai,
                "rank_candidates",
                AsyncMock(return_value=["Mission: SPACE", "Space Mountain"]),
            ) as rank:
                reply = asyncio.run(answers.respond("space", {}))
        rank.assert_awaited_once()
        self.assertEqual(reply["suggestions"][0], "Mission: SPACE")

    # ---- daily plan ---------------------------------------------------

    def test_plan_question_with_a_time_limit_and_kids(self):
        reply = asyncio.run(
            answers.respond("We have kids 6 and 9 at Magic Kingdom until 2pm, what should we do first?", {})
        )
        self.assertTrue(reply["text"].startswith("Here is a plan for Magic Kingdom until 2 PM."))
        self.assertIn("Start with Big Thunder Mountain Railroad (10 min).", reply["text"])
        self.assertEqual(reply["context"], {"park": "mk", "intent": "plan"})
        block = reply["blocks"][0]
        self.assertEqual(block["type"], "ranks")
        self.assertEqual(block["title"], "Your plan — Magic Kingdom")
        self.assertEqual(
            [row["label"] for row in block["rows"]],
            [
                "Big Thunder Mountain Railroad",
                "Buzz Lightyear's Space Ranger Spin",
                "Space Mountain",
                "Test Fireworks",
            ],
        )
        self.assertIn("Built from live waits", reply["blocks"][-1]["text"])
        self.assertNotIn("ai", reply)
        self.assertNotIn("_choices", reply)

    def test_plan_without_a_park_asks_which_park(self):
        reply = asyncio.run(answers.respond("Make a day plan", {}))
        self.assertEqual(reply["text"], "Which park do you want a plan for?")
        self.assertEqual(len(reply["suggestions"]), 4)
        self.assertEqual(reply["context"]["intent"], "plan_needs_park")

    def test_what_should_i_ride_next_is_not_a_plan(self):
        reply = asyncio.run(answers._answer("What should I ride next at Magic Kingdom?", {}))
        self.assertEqual(reply["context"].get("intent"), "next")

    def test_ai_orders_real_stops_for_the_plan(self):
        self.use_key()
        with mock.patch.object(
            ai,
            "plan_day",
            AsyncMock(return_value=["Space Mountain", "Big Thunder Mountain Railroad"]),
        ) as plan:
            reply = asyncio.run(
                answers.respond("We have kids 6 and 9 at Magic Kingdom until 2pm, what should we do first?", {})
            )
        plan.assert_awaited_once()
        message, facts, names = plan.await_args.args
        self.assertIn("until 2pm", message)
        self.assertIn("Guest time limit: until 2 PM", facts)
        self.assertIn("Down right now (do not use): Haunted Mansion", facts)
        self.assertIn("Space Mountain", names)
        self.assertNotIn("Haunted Mansion", names)
        self.assertEqual(
            [row["label"] for row in reply["blocks"][0]["rows"]],
            ["Space Mountain", "Big Thunder Mountain Railroad"],
        )
        self.assertIn("AI ordered these stops", reply["blocks"][-1]["text"])
        self.assertEqual(reply["ai"], {"provider": "groq", "model": "openai/gpt-oss-20b"})

    def test_ai_plan_with_an_unknown_stop_falls_back_to_rules(self):
        self.use_key()
        with mock.patch.object(ai, "plan_day", AsyncMock(return_value=["Moon Ride"])):
            reply = asyncio.run(answers._answer("Make a day plan for Magic Kingdom", {}))
        self.assertNotIn("ai", reply)
        self.assertIn("Built from live waits", reply["blocks"][-1]["text"])
        self.assertEqual(reply["blocks"][0]["rows"][0]["label"], "Big Thunder Mountain Railroad")

    # ---- daily recap --------------------------------------------------

    def test_recap_uses_the_busiest_park_waits_closures_and_fireworks(self):
        reply = asyncio.run(answers.respond("How does today look?", {}))
        self.assertIn("Magic Kingdom is the busiest park right now, with a median wait of 45 minutes.", reply["text"])
        self.assertIn("The longest line is Seven Dwarfs Mine Train at Magic Kingdom, 75 minutes.", reply["text"])
        self.assertIn("1 ride down right now: Haunted Mansion.", reply["text"])
        self.assertIn("Test Fireworks is at 11:59 PM at Magic Kingdom.", reply["text"])
        self.assertIn("Animal Kingdom closed for the day.", reply["text"])
        self.assertEqual(reply["context"], {"park": "mk", "intent": "recap"})
        titles = [b.get("title") for b in reply["blocks"] if b["type"] == "list"]
        self.assertIn("Parks right now", titles)
        self.assertIn("Down right now", titles)
        self.assertNotIn("ai", reply)

    def test_recap_for_one_park_stays_in_that_park(self):
        reply = asyncio.run(answers.respond("How does today look at EPCOT?", {}))
        self.assertTrue(reply["text"].startswith("EPCOT is at a median wait of 25 minutes right now."))
        self.assertIn("The longest line is Mission: SPACE at EPCOT, 60 minutes.", reply["text"])
        self.assertNotIn("Magic Kingdom", reply["text"])
        self.assertEqual(reply["context"], {"park": "epcot", "intent": "recap"})
        titles = [b.get("title") for b in reply["blocks"] if b["type"] == "list"]
        self.assertEqual(titles, ["EPCOT right now"])

    def test_ai_writes_the_recap_paragraph(self):
        self.use_key()
        with mock.patch.object(
            ai,
            "write_recap",
            AsyncMock(return_value=["Magic Kingdom is busiest today.", "Space Mountain has the longest line.", "Fireworks are at 11:59 PM."]),
        ) as recap:
            reply = asyncio.run(answers.respond("How does today look?", {}))
        recap.assert_awaited_once()
        message, facts = recap.await_args.args
        self.assertEqual(message, "How does today look?")
        self.assertIn("Busiest park: Magic Kingdom (median wait 45 min)", facts)
        self.assertIn("Down right now: Haunted Mansion (Magic Kingdom)", facts)
        self.assertEqual(
            reply["text"],
            "Magic Kingdom is busiest today. Space Mountain has the longest line. Fireworks are at 11:59 PM.",
        )
        self.assertEqual(reply["ai"], {"provider": "groq", "model": "openai/gpt-oss-20b"})
        self.assertTrue(reply["blocks"])

    def test_ai_recap_failure_uses_the_rule_text(self):
        self.use_key()
        with mock.patch.object(ai, "write_recap", AsyncMock(return_value=None)):
            reply = asyncio.run(answers.respond("How does today look?", {}))
        self.assertIn("Magic Kingdom is the busiest park right now", reply["text"])
        self.assertNotIn("ai", reply)

    def test_plan_and_recap_questions_are_not_sent_to_the_parse_step(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock()) as parse:
            with mock.patch.object(ai, "rank_candidates", AsyncMock()) as rank:
                asyncio.run(answers.respond("How does today look?", {}))
                asyncio.run(answers.respond("Make a day plan for Magic Kingdom", {}))
        parse.assert_not_awaited()
        rank.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
