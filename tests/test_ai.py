"""Checks for the optional AI fallback (OpenRouter, Gemini and Groq)."""

import asyncio
import json
import os
import unittest
from datetime import date
from unittest import mock
from unittest.mock import AsyncMock

import ai
import answers

CATALOG = {
    "rides": [
        {"name": "Space Mountain", "park": "mk", "type": "ATTRACTION"},
        {"name": "Big Thunder Mountain Railroad", "park": "mk", "type": "ATTRACTION"},
        {"name": "Avatar Flight of Passage", "park": "ak", "type": "ATTRACTION"},
        {"name": "Fantasmic!", "park": "hs", "type": "SHOW"},
        {"name": "Happily Ever After", "park": "mk", "type": "SHOW"},
    ],
    "parks": [
        {"key": "mk", "name": "Magic Kingdom"},
        {"key": "epcot", "name": "EPCOT"},
        {"key": "hs", "name": "Hollywood Studios"},
        {"key": "ak", "name": "Animal Kingdom"},
    ],
}

TODAY = date(2026, 12, 22)


def parse(**overrides) -> str | None:
    raw = {"intent": "none", "rides": [], "parks": [], "day": "none", "show_kind": "none"}
    raw.update(overrides)
    return ai.question_from_parse(raw, CATALOG, today=TODAY)


class QuestionFromParseTests(unittest.TestCase):
    def test_none_or_unknown_intent_is_not_used(self):
        self.assertIsNone(parse(intent="none"))
        self.assertIsNone(parse(intent="tell_a_joke"))
        self.assertIsNone(parse(intent="ride_wait", rides=["Moon Ride"]))

    def test_ride_wait_uses_exact_catalog_name(self):
        self.assertEqual(
            parse(intent="ride_wait", rides=["space mountain"]),
            "How long is the wait for Space Mountain?",
        )
        self.assertEqual(
            parse(intent="ride_wait", rides=["BIG THUNDER MOUNTAIN RAILROAD"]),
            "How long is the wait for Big Thunder Mountain Railroad?",
        )

    def test_wait_or_status_for_a_show_asks_for_showtime(self):
        self.assertEqual(
            parse(intent="ride_wait", rides=["Fantasmic"]),
            "What time is Fantasmic!?",
        )

    def test_compare_rides_keeps_two_or_three_real_rides(self):
        self.assertEqual(
            parse(intent="compare_rides", rides=["Space Mountain", "Big Thunder Mountain Railroad"]),
            "Compare Space Mountain and Big Thunder Mountain Railroad?",
        )
        self.assertEqual(
            parse(
                intent="compare_rides",
                rides=["Space Mountain", "Avatar Flight of Passage", "Fantasmic!"],
            ),
            "Compare Space Mountain and Avatar Flight of Passage?",
        )
        self.assertIsNone(parse(intent="compare_rides", rides=["Space Mountain"]))

    def test_best_time_carries_tomorrow_and_dates(self):
        self.assertEqual(
            parse(intent="ride_best", rides=["Space Mountain"], day="tomorrow"),
            "Best time for Space Mountain tomorrow?",
        )
        self.assertEqual(
            parse(intent="ride_best", rides=["Space Mountain"], day="2026-12-24"),
            "Best time for Space Mountain on Dec 24?",
        )

    def test_day_is_ignored_when_past_or_too_far(self):
        self.assertEqual(
            parse(intent="ride_wait", rides=["Space Mountain"], day="2026-12-01"),
            "How long is the wait for Space Mountain?",
        )
        self.assertEqual(
            parse(intent="ride_wait", rides=["Space Mountain"], day="2027-12-23"),
            "How long is the wait for Space Mountain?",
        )

    def test_hours_for_one_park_or_all_parks(self):
        self.assertEqual(parse(intent="hours", parks=["mk"]), "What are the hours for Magic Kingdom?")
        self.assertEqual(
            parse(intent="hours", parks=["mk"], day="2026-12-23"),
            "What are the hours for Magic Kingdom on Dec 23?",
        )
        self.assertEqual(parse(intent="hours"), "What are the park hours?")
        self.assertEqual(parse(intent="hours", day="tomorrow"), "What are the park hours tomorrow?")
        self.assertEqual(parse(intent="hours", parks=["epcot", "hs"]), "What are the park hours?")

    def test_park_questions_filter_bad_park_keys(self):
        self.assertEqual(parse(intent="park_busy", parks=["mk"]), "How busy is Magic Kingdom?")
        self.assertEqual(
            parse(intent="park_busy", parks=["mk", "epcot"]),
            "Compare Magic Kingdom and EPCOT?",
        )
        self.assertEqual(parse(intent="park_busy"), "Which park is busiest?")
        self.assertEqual(parse(intent="park_busy", parks=["moon"]), "Which park is busiest?")
        self.assertEqual(
            parse(intent="compare_parks", parks=["mk", "epcot"]),
            "Compare Magic Kingdom and EPCOT?",
        )
        self.assertIsNone(parse(intent="compare_parks"))

    def test_longest_next_and_shortest(self):
        self.assertEqual(parse(intent="longest"), "Longest waits right now")
        self.assertEqual(
            parse(intent="longest", parks=["ak"]),
            "What are the longest waits at Animal Kingdom?",
        )
        self.assertEqual(parse(intent="next"), "What should I ride next?")
        self.assertEqual(
            parse(intent="next", parks=["mk"]),
            "What should I ride next at Magic Kingdom?",
        )
        self.assertEqual(parse(intent="shortest_ride"), "Which ride has the shortest wait?")

    def test_show_needs_a_real_show_not_a_ride(self):
        self.assertEqual(parse(intent="show", rides=["Fantasmic"]), "What time is Fantasmic!?")
        self.assertIsNone(parse(intent="show", rides=["Space Mountain"]))
        self.assertIsNone(parse(intent="show"))

    def test_shows_parades_and_fireworks(self):
        self.assertEqual(parse(intent="shows"), "What shows are there?")
        self.assertEqual(
            parse(intent="shows", parks=["hs"], show_kind="parade"),
            "What parades are at Hollywood Studios?",
        )
        self.assertEqual(
            parse(intent="shows", show_kind="fireworks"),
            "What fireworks are there?",
        )
        self.assertEqual(
            parse(intent="shows", parks=["mk"], show_kind="bogus"),
            "What shows are at Magic Kingdom?",
        )

    def test_closed_restaurants_and_lightning(self):
        self.assertEqual(parse(intent="closed"), "What's closed right now?")
        self.assertEqual(
            parse(intent="closed", parks=["ak"]),
            "What's closed at Animal Kingdom?",
        )
        self.assertEqual(parse(intent="restaurants"), "What restaurants are open?")
        self.assertEqual(
            parse(intent="restaurants", parks=["epcot"]),
            "What restaurants are at EPCOT?",
        )
        self.assertEqual(
            parse(intent="lightning", rides=["Space Mountain"]),
            "Lightning Lane for Space Mountain?",
        )
        self.assertEqual(
            parse(intent="lightning", parks=["mk"]),
            "Lightning Lane at Magic Kingdom?",
        )
        self.assertEqual(parse(intent="lightning"), "How does Lightning Lane work?")


class FakeResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class FakeClient:
    response: FakeResponse | None = None
    responses: list[FakeResponse] = []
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
        if FakeClient.responses:
            return FakeClient.responses.pop(0)
        return FakeClient.response


class GroqRequestTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()
        FakeClient.response = None
        FakeClient.responses = []
        FakeClient.error = None
        FakeClient.calls = []
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.key = mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-key"})
        self.key.start()
        self.addCleanup(self.key.stop)

    def test_request_sends_key_and_returns_content(self):
        FakeClient.response = FakeResponse(
            200, {"choices": [{"message": {"content": '{"intent":"none"}'}}]}
        )
        content = asyncio.run(ai._ask_groq({"model": "openai/gpt-oss-20b"}))
        self.assertEqual(content, '{"intent":"none"}')
        call = FakeClient.calls[0]
        self.assertEqual(call["url"], ai.GROQ_URL)
        self.assertEqual(call["headers"]["Authorization"], "Bearer test-key")
        self.assertNotIn("test-key", json.dumps(call["json"]))

    def test_http_error_returns_none(self):
        FakeClient.response = FakeResponse(429, {"error": "rate limited"})
        self.assertIsNone(asyncio.run(ai._ask_groq({"model": "m"})))

    def test_network_error_returns_none(self):
        FakeClient.error = RuntimeError("offline")
        self.assertIsNone(asyncio.run(ai._ask_groq({"model": "m"})))

    def test_payload_asks_for_strict_json_schema(self):
        payload = ai._build_payload(
            "when is the rocket coaster shortest",
            {"park": "mk"},
            CATALOG,
        )
        self.assertEqual(payload["model"], "openai/gpt-oss-20b")
        self.assertEqual(payload["temperature"], 0)
        fmt = payload["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertTrue(fmt["json_schema"]["strict"])
        schema = fmt["json_schema"]["schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(
            set(schema["required"]),
            {"intent", "rides", "parks", "day", "show_kind"},
        )
        user = payload["messages"][1]["content"]
        self.assertIn("when is the rocket coaster shortest", user)
        self.assertIn("Magic Kingdom [mk]", user)
        self.assertIn("Space Mountain (ride)", user)
        self.assertIn("Fantasmic! (show)", user)
        self.assertIn("last park in focus: mk", user)

    def test_parse_question_returns_rule_question(self):
        reply = {
            "intent": "ride_wait",
            "rides": ["Space Mountain"],
            "parks": [],
            "day": "none",
            "show_kind": "none",
        }
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=json.dumps(reply))):
            question = asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY))
        self.assertEqual(question, "How long is the wait for Space Mountain?")

    def test_parse_question_rejects_bad_json(self):
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value="not json")):
            self.assertIsNone(asyncio.run(ai.parse_question("rocket ride", {}, CATALOG, today=TODAY)))

    def test_model_can_be_overridden(self):
        with mock.patch.dict(os.environ, {"GROQ_MODEL": "openai/gpt-oss-120b"}):
            self.assertEqual(ai._build_payload("hi", {}, CATALOG)["model"], "openai/gpt-oss-120b")


class OpenRouterRequestTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()
        FakeClient.response = None
        FakeClient.responses = []
        FakeClient.error = None
        FakeClient.calls = []
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env = mock.patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "or-key",
                "OPENROUTER_MODEL": "",
                "GEMINI_API_KEY": "",
                "GROQ_API_KEY": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_openrouter_is_first_choice(self):
        self.assertEqual(ai.provider(), "openrouter")
        self.assertEqual(ai.provider_order(), ["openrouter"])
        self.assertTrue(ai.enabled())
        self.assertEqual(
            ai.model_used(),
            {"provider": "openrouter", "model": ai.OPENROUTER_DEFAULT_MODEL},
        )

    def test_full_order_is_openrouter_gemini_groq(self):
        with mock.patch.dict(
            os.environ, {"GEMINI_API_KEY": "gem-key", "GROQ_API_KEY": "groq-key"}
        ):
            self.assertEqual(ai.provider_order(), ["openrouter", "gemini", "groq"])
            self.assertEqual(ai.provider(), "openrouter")

    def test_request_sends_key_and_returns_content(self):
        FakeClient.response = FakeResponse(
            200, {"choices": [{"message": {"content": '{"intent":"none"}'}}]}
        )
        content = asyncio.run(ai._ask_openrouter({"model": ai.openrouter_model()}))
        self.assertEqual(content, '{"intent":"none"}')
        call = FakeClient.calls[0]
        self.assertEqual(call["url"], ai.OPENROUTER_URL)
        self.assertEqual(call["headers"]["Authorization"], "Bearer or-key")
        self.assertNotIn("or-key", json.dumps(call["json"]))

    def test_http_error_returns_none_and_logs_without_key(self):
        FakeClient.response = FakeResponse(429, {"error": "rate limited"})
        with self.assertLogs("mickey.ai", "WARNING") as logs:
            self.assertIsNone(asyncio.run(ai._ask_openrouter({"model": "m"})))
        line = "\n".join(logs.output)
        self.assertIn("OpenRouter", line)
        self.assertIn("429", line)
        self.assertNotIn("or-key", line)

    def test_network_error_returns_none(self):
        FakeClient.error = RuntimeError("offline")
        self.assertIsNone(asyncio.run(ai._ask_openrouter({"model": "m"})))

    def test_empty_content_returns_none(self):
        FakeClient.response = FakeResponse(200, {"choices": [{"message": {"content": ""}}]})
        self.assertIsNone(asyncio.run(ai._ask_openrouter({"model": "m"})))

    def test_payload_uses_strict_json_schema(self):
        payload = ai._build_openrouter_payload(
            "when is the rocket coaster shortest", {"park": "mk"}, CATALOG
        )
        self.assertEqual(payload["model"], ai.OPENROUTER_DEFAULT_MODEL)
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["max_tokens"], ai.OPENROUTER_MAX_TOKENS)
        fmt = payload["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertTrue(fmt["json_schema"]["strict"])
        schema = fmt["json_schema"]["schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(
            set(schema["required"]),
            {"intent", "rides", "parks", "day", "show_kind"},
        )
        self.assertEqual(payload["messages"][0]["content"], ai.SYSTEM_PROMPT)
        user = payload["messages"][1]["content"]
        self.assertIn("when is the rocket coaster shortest", user)
        self.assertIn("Magic Kingdom [mk]", user)
        self.assertIn("Space Mountain (ride)", user)
        self.assertIn("last park in focus: mk", user)

    def test_model_can_be_overridden(self):
        with mock.patch.dict(os.environ, {"OPENROUTER_MODEL": "z-ai/glm-5.3:free"}):
            self.assertEqual(ai.openrouter_model(), "z-ai/glm-5.3:free")
            self.assertEqual(
                ai._build_openrouter_payload("hi", {}, CATALOG)["model"],
                "z-ai/glm-5.3:free",
            )
            self.assertEqual(
                ai.model_used(), {"provider": "openrouter", "model": "z-ai/glm-5.3:free"}
            )
        self.assertEqual(ai.openrouter_model(), ai.OPENROUTER_DEFAULT_MODEL)

    def test_parse_question_routes_to_openrouter_and_records_model(self):
        FakeClient.response = FakeResponse(
            200,
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "ride_wait",
                                    "rides": ["Space Mountain"],
                                    "parks": [],
                                    "day": "none",
                                    "show_kind": "none",
                                }
                            )
                        }
                    }
                ]
            },
        )
        async def run():
            question = await ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY)
            return question, ai.last_used()

        with mock.patch.object(ai, "_ask_gemini", AsyncMock()) as gemini:
            question, used = asyncio.run(run())
        gemini.assert_not_awaited()
        self.assertEqual(question, "How long is the wait for Space Mountain?")
        self.assertEqual(
            used,
            {"provider": "openrouter", "model": ai.OPENROUTER_DEFAULT_MODEL},
        )

    def test_fenced_json_is_accepted(self):
        body = json.dumps(
            {
                "intent": "ride_wait",
                "rides": ["Space Mountain"],
                "parks": [],
                "day": "none",
                "show_kind": "none",
            }
        )
        with mock.patch.object(ai, "_ask_openrouter", AsyncMock(return_value="```json\n" + body + "\n```")):
            question = asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY))
        self.assertEqual(question, "How long is the wait for Space Mountain?")

    def test_falls_back_to_gemini_when_openrouter_fails(self):
        reply = {
            "intent": "ride_wait",
            "rides": ["Space Mountain"],
            "parks": [],
            "day": "none",
            "show_kind": "none",
        }
        async def run():
            question = await ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY)
            return question, ai.last_used()

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gem-key"}):
            with mock.patch.object(ai, "_ask_openrouter", AsyncMock(return_value=None)) as first:
                with mock.patch.object(
                    ai, "_ask_gemini", AsyncMock(return_value=json.dumps(reply))
                ) as second:
                    question, used = asyncio.run(run())
        first.assert_awaited_once()
        second.assert_awaited_once()
        self.assertEqual(question, "How long is the wait for Space Mountain?")
        self.assertEqual(used, {"provider": "gemini", "model": "gemini-3.5-flash-lite"})

    def test_falls_back_to_gemini_when_openrouter_returns_non_json(self):
        reply = {
            "intent": "ride_wait",
            "rides": ["Space Mountain"],
            "parks": [],
            "day": "none",
            "show_kind": "none",
        }
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "gem-key"}):
            with mock.patch.object(ai, "_ask_openrouter", AsyncMock(return_value="sorry")):
                with mock.patch.object(
                    ai, "_ask_gemini", AsyncMock(return_value=json.dumps(reply))
                ) as second:
                    question = asyncio.run(
                        ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY)
                    )
        second.assert_awaited_once()
        self.assertEqual(question, "How long is the wait for Space Mountain?")


class GeminiRequestTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()
        FakeClient.response = None
        FakeClient.responses = []
        FakeClient.error = None
        FakeClient.calls = []
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env = mock.patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "",
                "GROQ_API_KEY": "",
                "GEMINI_API_KEY": "gem-key",
                "GEMINI_MODEL": "",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_gemini_is_used_when_only_its_key_is_set(self):
        self.assertEqual(ai.provider(), "gemini")
        self.assertTrue(ai.enabled())

    def test_gemini_wins_over_groq_when_openrouter_is_not_set(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "groq-key"}):
            self.assertEqual(ai.provider_order(), ["gemini", "groq"])
            self.assertEqual(ai.provider(), "gemini")

    def test_request_sends_key_header_and_returns_text(self):
        FakeClient.response = FakeResponse(
            200,
            {"candidates": [{"content": {"parts": [{"text": '{"intent":"none"}'}]}}]},
        )
        content = asyncio.run(ai._ask_gemini(ai._build_gemini_payload("hi", {}, CATALOG)))
        self.assertEqual(content, '{"intent":"none"}')
        call = FakeClient.calls[0]
        self.assertEqual(
            call["url"],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
        )
        self.assertEqual(call["headers"]["x-goog-api-key"], "gem-key")
        self.assertNotIn("gem-key", json.dumps(call["json"]))
        self.assertNotIn("gem-key", call["url"])

    def test_thought_parts_are_skipped(self):
        FakeClient.response = FakeResponse(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "thinking...", "thought": True},
                                {"text": '{"intent":"none"}'},
                            ]
                        }
                    }
                ]
            },
        )
        content = asyncio.run(ai._ask_gemini({}))
        self.assertEqual(content, '{"intent":"none"}')

    def test_http_error_returns_none(self):
        FakeClient.response = FakeResponse(429, {"error": "quota"})
        self.assertIsNone(asyncio.run(ai._ask_gemini({})))

    def test_network_error_and_blocked_reply_return_none(self):
        FakeClient.error = RuntimeError("offline")
        self.assertIsNone(asyncio.run(ai._ask_gemini({})))
        FakeClient.error = None
        FakeClient.response = FakeResponse(200, {"promptFeedback": {"blockReason": "OTHER"}})
        self.assertIsNone(asyncio.run(ai._ask_gemini({})))

    def test_payload_uses_system_prompt_and_json_schema(self):
        payload = ai._build_gemini_payload("when is the rocket coaster shortest", {"park": "mk"}, CATALOG)
        self.assertEqual(payload["systemInstruction"]["parts"][0]["text"], ai.SYSTEM_PROMPT)
        user = payload["contents"][0]["parts"][0]["text"]
        self.assertIn("when is the rocket coaster shortest", user)
        self.assertIn("Magic Kingdom [mk]", user)
        self.assertIn("Space Mountain (ride)", user)
        self.assertIn("last park in focus: mk", user)
        config = payload["generationConfig"]
        self.assertEqual(config["responseMimeType"], "application/json")
        self.assertEqual(config["responseJsonSchema"], ai.SCHEMA)
        self.assertEqual(config["maxOutputTokens"], 1024)
        self.assertNotIn("temperature", config)

    def test_model_can_be_overridden(self):
        with mock.patch.dict(os.environ, {"GEMINI_MODEL": "gemini-3.8-flash"}):
            self.assertEqual(ai.gemini_model(), "gemini-3.8-flash")
        self.assertEqual(ai.gemini_model(), "gemini-3.5-flash-lite")

    def test_http_error_is_logged_without_the_key(self):
        FakeClient.response = FakeResponse(
            404,
            {
                "error": {
                    "code": 404,
                    "message": "models/gemini-2.5-flash-lite is no longer available to new users.",
                }
            },
        )
        with self.assertLogs("mickey.ai", "WARNING") as logs:
            self.assertIsNone(asyncio.run(ai._ask_gemini({})))
        line = "\n".join(logs.output)
        self.assertIn("404", line)
        self.assertIn("no longer available to new users", line)
        self.assertIn("gemini-3.5-flash-lite", line)
        self.assertNotIn("gem-key", line)

    def test_non_json_reply_is_logged(self):
        FakeClient.response = FakeResponse(
            200, {"candidates": [{"content": {"parts": [{"text": "I cannot help"}]}}]}
        )
        with self.assertLogs("mickey.ai", "WARNING") as logs:
            result = asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY))
        self.assertIsNone(result)
        self.assertIn("was not JSON", "\n".join(logs.output))

    def test_parse_question_routes_to_gemini(self):
        reply = {
            "intent": "ride_wait",
            "rides": ["Space Mountain"],
            "parks": [],
            "day": "none",
            "show_kind": "none",
        }
        FakeClient.response = FakeResponse(
            200, {"candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}}]}
        )
        with mock.patch.object(ai, "_ask_groq", AsyncMock()) as groq:
            question = asyncio.run(ai.parse_question("that rocket ride", {}, CATALOG, today=TODAY))
        groq.assert_not_awaited()
        self.assertEqual(question, "How long is the wait for Space Mountain?")


class NoKeyTests(unittest.TestCase):
    def test_no_key_means_no_call(self):
        with mock.patch.dict(
            os.environ, {"OPENROUTER_API_KEY": "", "GROQ_API_KEY": "", "GEMINI_API_KEY": ""}
        ):
            self.assertFalse(ai.enabled())
            self.assertEqual(ai.provider(), "")
            self.assertEqual(ai.model_used(), {})
            with mock.patch.object(ai, "_ask_groq", AsyncMock()) as groq:
                with mock.patch.object(ai, "_ask_gemini", AsyncMock()) as gemini:
                    result = asyncio.run(ai.parse_question("rocket ride", {}, CATALOG, today=TODAY))
        self.assertIsNone(result)
        groq.assert_not_awaited()
        gemini.assert_not_awaited()


def ride(ride_id: str, name: str, park: str, wait: int | None = 30, kind: str = "ATTRACTION") -> dict:
    return {
        "id": ride_id,
        "name": name,
        "park": park,
        "type": kind,
        "status": "OPERATING",
        "wait": wait,
        "aliases": [answers.parkdata.name_key(name)],
    }


def park_entry(key: str, name: str, rides: list[dict]) -> dict:
    return {
        "key": key,
        "name": name,
        "rides": rides,
        "stats": {"median": 45, "longest": None, "shortest": None},
        "info": {"closed": False},
        "state": {"state": "open", "label": "Open"},
    }


POOL = [
    ride("sm", "Space Mountain", "mk", 55),
    ride("btm", "Big Thunder Mountain Railroad", "mk", 35),
    ride("fop", "Avatar Flight of Passage", "ak", 85),
    ride("fant", "Fantasmic!", "hs", None, "SHOW"),
]
WORLD = {
    "mk": park_entry("mk", "Magic Kingdom", [POOL[0], POOL[1]]),
    "ak": park_entry("ak", "Animal Kingdom", [POOL[2]]),
    "hs": park_entry("hs", "Hollywood Studios", [POOL[3]]),
}


class FallbackTests(unittest.TestCase):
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

    def use_key(self, value: str = "test-key") -> None:
        patcher = mock.patch.dict(os.environ, {"GROQ_API_KEY": value})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_gemini_key_only_uses_gemini_end_to_end(self):
        patcher = mock.patch.dict(
            os.environ,
            {"OPENROUTER_API_KEY": "", "GROQ_API_KEY": "", "GEMINI_API_KEY": "gem-key"},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        FakeClient.calls = []
        FakeClient.response = FakeResponse(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "intent": "ride_wait",
                                            "rides": ["Space Mountain"],
                                            "parks": [],
                                            "day": "none",
                                            "show_kind": "none",
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        reply = asyncio.run(answers.respond("that rocket hill with the fast cars", {}))
        self.assertEqual(len(FakeClient.calls), 1)
        self.assertIn("generativelanguage.googleapis.com", FakeClient.calls[0]["url"])
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertEqual(reply["context"]["intent"], "ride_wait")
        self.assertEqual(reply["ai"], {"provider": "gemini", "model": "gemini-3.5-flash-lite"})

    def test_rules_first_never_calls_ai_when_rule_matches(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock()) as parse:
            reply = asyncio.run(answers.respond("How long is the wait for Space Mountain?", {}))
        parse.assert_not_awaited()
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertEqual(reply["blocks"][0]["type"], "hero")
        self.assertNotIn("_unmatched", reply)
        self.assertNotIn("ai", reply)

    def test_unmatched_question_goes_to_ai_then_rules(self):
        self.use_key()
        with mock.patch.object(
            ai, "parse_question", AsyncMock(return_value="How long is the wait for Space Mountain?")
        ) as parse:
            reply = asyncio.run(answers.respond("that rocket hill with the fast cars", {}))
        parse.assert_awaited_once()
        message, context, catalog = parse.await_args.args
        self.assertEqual(message, "that rocket hill with the fast cars")
        self.assertEqual(context, {})
        names = {item["name"] for item in catalog["rides"]}
        self.assertIn("Space Mountain", names)
        self.assertIn("Fantasmic!", names)
        self.assertEqual(len(catalog["parks"]), 6)
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertEqual(reply["context"]["intent"], "ride_wait")
        self.assertNotIn("_unmatched", reply)

    def test_compare_question_end_to_end_from_groq_json(self):
        self.use_key()
        body = json.dumps({
            "intent": "compare_rides",
            "rides": ["Space Mountain", "Big Thunder Mountain Railroad"],
            "parks": [],
            "day": "none",
            "show_kind": "none",
        })
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=body)):
            reply = asyncio.run(
                answers.respond("which is faster, the coaster with rockets or the runaway mine cart?", {})
            )
        block = reply["blocks"][0]
        self.assertEqual(block["type"], "compare")
        self.assertEqual(
            [row["name"] for row in block["rows"]],
            ["Big Thunder Mountain Railroad", "Space Mountain"],
        )
        self.assertEqual(reply["context"]["intent"], "compare_rides")
        self.assertEqual(reply["ai"], {"provider": "groq", "model": "openai/gpt-oss-20b"})

    def test_ai_label_shows_the_model_override(self):
        patcher = mock.patch.dict(
            os.environ,
            {"GROQ_API_KEY": "", "GEMINI_API_KEY": "gem-key", "GEMINI_MODEL": "gemini-3.8-flash"},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertEqual(ai.model_used(), {"provider": "gemini", "model": "gemini-3.8-flash"})

    def test_openrouter_failure_falls_back_to_gemini_end_to_end(self):
        patcher = mock.patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "or-key",
                "GROQ_API_KEY": "",
                "GEMINI_API_KEY": "gem-key",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        FakeClient.calls = []
        FakeClient.responses = [
            FakeResponse(429, {"error": {"message": "rate limited"}}),
            FakeResponse(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "intent": "ride_wait",
                                                "rides": ["Space Mountain"],
                                                "parks": [],
                                                "day": "none",
                                                "show_kind": "none",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            ),
        ]
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        reply = asyncio.run(answers.respond("that rocket hill with the fast cars", {}))
        self.assertEqual(len(FakeClient.calls), 2)
        self.assertEqual(FakeClient.calls[0]["url"], ai.OPENROUTER_URL)
        self.assertIn("generativelanguage.googleapis.com", FakeClient.calls[1]["url"])
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertEqual(reply["ai"], {"provider": "gemini", "model": "gemini-3.5-flash-lite"})

    def test_openrouter_success_labels_openrouter(self):
        patcher = mock.patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "or-key",
                "GROQ_API_KEY": "",
                "GEMINI_API_KEY": "gem-key",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        FakeClient.calls = []
        FakeClient.responses = [
            FakeResponse(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "intent": "ride_wait",
                                        "rides": ["Space Mountain"],
                                        "parks": [],
                                        "day": "none",
                                        "show_kind": "none",
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        ]
        patcher = mock.patch.object(ai.httpx, "AsyncClient", FakeClient)
        patcher.start()
        self.addCleanup(patcher.stop)
        reply = asyncio.run(answers.respond("that rocket hill with the fast cars", {}))
        self.assertEqual(len(FakeClient.calls), 1)
        self.assertEqual(FakeClient.calls[0]["url"], ai.OPENROUTER_URL)
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertEqual(
            reply["ai"],
            {"provider": "openrouter", "model": ai.OPENROUTER_DEFAULT_MODEL},
        )

    def test_no_key_keeps_the_normal_unmatched_reply(self):
        patcher = mock.patch.dict(
            os.environ, {"OPENROUTER_API_KEY": "", "GROQ_API_KEY": "", "GEMINI_API_KEY": ""}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(ai, "parse_question", AsyncMock()) as parse:
            reply = asyncio.run(answers.respond("tell me a joke about dragons", {}))
        parse.assert_not_awaited()
        self.assertTrue(reply["text"].startswith("I can help with live waits"))
        self.assertEqual(reply["blocks"], [])
        self.assertNotIn("_unmatched", reply)
        self.assertNotIn("ai", reply)

    def test_ai_unavailable_keeps_the_normal_reply(self):
        self.use_key()
        with mock.patch.object(ai, "_ask_groq", AsyncMock(return_value=None)):
            reply = asyncio.run(answers.respond("tell me a joke about dragons", {}))
        self.assertTrue(reply["text"].startswith("I can help with live waits"))
        self.assertNotIn("_unmatched", reply)
        self.assertNotIn("ai", reply)

    def test_ai_error_keeps_the_normal_reply(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock(side_effect=RuntimeError("boom"))):
            reply = asyncio.run(answers.respond("tell me a joke about dragons", {}))
        self.assertTrue(reply["text"].startswith("I can help with live waits"))

    def test_ai_question_that_still_does_not_match_keeps_the_original(self):
        self.use_key()
        with mock.patch.object(
            ai, "parse_question", AsyncMock(return_value="How long is the wait for Moon Ride?")
        ):
            reply = asyncio.run(answers.respond("how long do we wait for the moon ride", {}))
        self.assertEqual(
            reply["text"],
            "I could not match that ride. Which attraction do you mean?",
        )
        self.assertNotIn("_unmatched", reply)

    def test_off_topic_question_is_not_sent_to_ai(self):
        self.use_key()
        with mock.patch.object(ai, "parse_question", AsyncMock()) as parse:
            reply = asyncio.run(answers.respond("what is the weather like tomorrow?", {}))
        parse.assert_not_awaited()
        self.assertIn("weather feed", reply["text"])

    def test_data_error_is_not_sent_to_ai(self):
        self.use_key()
        error = answers.DataError("offline")
        with mock.patch.object(answers, "ride_pool", AsyncMock(side_effect=error)):
            with mock.patch.object(ai, "parse_question", AsyncMock()) as parse:
                reply = asyncio.run(answers.respond("How long is the wait for Space Mountain?", {}))
        parse.assert_not_awaited()
        self.assertIn("cannot reach the park data", reply["text"])


if __name__ == "__main__":
    unittest.main()
