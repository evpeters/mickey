"""Checks for ride matching, unsure matches, park clues and intent order."""

import asyncio
import os
import unittest
from datetime import datetime
from unittest import mock
from unittest.mock import AsyncMock

import ai
import answers


def ride(ride_id: str, name: str, park: str, wait: int | None = 30, kind: str = "ATTRACTION") -> dict:
    return {
        "id": ride_id,
        "name": name,
        "park": park,
        "type": kind,
        "status": "OPERATING",
        "wait": wait,
        "aliases": sorted(answers.parkdata.aliases_for(name)),
    }


def spot(name: str, status: str = "OPERATING") -> dict:
    return {
        "name": name,
        "status": status,
        "aliases": sorted(answers.parkdata.aliases_for(name)),
    }


def park_entry(key: str, name: str, rides: list[dict], restaurants: list[dict] | None = None) -> dict:
    return {
        "key": key,
        "name": name,
        "rides": rides,
        "restaurants": restaurants or [],
        "stats": {"median": 30, "longest": None, "shortest": None},
        "info": {"closed": False},
        "state": {"state": "open", "label": "Open"},
    }


BUZZ = ride("buzz", "Buzz Lightyear's Space Ranger Spin", "mk", 25)
SPACE = ride("sm", "Space Mountain", "mk", 55)
MISSION = ride("ms", "Mission: SPACE", "epcot", 20)
EARTH = ride("se", "Spaceship Earth", "epcot", 15)
COASTER = ride("rnr", "Rock 'n' Roller Coaster Starring Aerosmith", "hs", 40)
SOARIN = ride("soarin", "Soarin' Around the World", "epcot", 30)
THUNDER = ride("btm", "Big Thunder Mountain Railroad", "mk", 35)
NEMO = ride("nemo", "Finding Nemo: The Big Blue... and Beyond!", "ak", 15)
TRAIN = ride("train", "Wildlife Express Train", "ak", 10)
MINE = ride("mine", "Seven Dwarfs Mine Train", "mk", 75)

# Buzz comes first, as in the live feed: a tie must not hand it the win.
POOL = [BUZZ, SPACE, MISSION, EARTH, COASTER, SOARIN, THUNDER, NEMO, TRAIN, MINE]
WORLD = {
    "mk": park_entry(
        "mk",
        "Magic Kingdom",
        [BUZZ, SPACE, THUNDER, MINE],
        [spot("Be Our Guest Restaurant"), spot("Sleepy Hollow", "CLOSED")],
    ),
    "epcot": park_entry("epcot", "EPCOT", [MISSION, EARTH, SOARIN]),
    "hs": park_entry("hs", "Hollywood Studios", [COASTER]),
    "ak": park_entry("ak", "Animal Kingdom", [NEMO, TRAIN]),
}


def schedule_today() -> list[dict]:
    day = datetime.now(answers.ET).date().isoformat()
    return [
        {
            "date": day,
            "type": "OPERATING",
            "openingTime": f"{day}T09:00:00-05:00",
            "closingTime": f"{day}T23:00:00-05:00",
        }
    ]


class MatchingTests(unittest.TestCase):
    def setUp(self):
        ai.clear_cache()

        async def pool():
            return POOL

        async def live():
            return WORLD

        async def schedule(_key):
            return schedule_today()

        for name, fn in (("ride_pool", pool), ("world_live", live), ("park_schedule", schedule)):
            patcher = mock.patch.object(answers, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    def answer(self, question: str, context: dict | None = None) -> dict:
        return asyncio.run(answers._answer(question, context or {}))

    # ---- one shared word is not a match -------------------------------

    def test_one_shared_word_does_not_pick_a_ride(self):
        self.assertEqual(answers.match_rides("space coaster", POOL), [])
        self.assertEqual(answers.match_rides("space roller coaster", POOL), [])
        self.assertEqual(answers.match_rides("outer space ride", POOL), [])
        self.assertEqual(answers.match_rides("the space one", POOL), [])
        self.assertEqual(answers.match_rides("roller coaster in space", POOL), [])

    def test_space_coaster_never_answers_with_buzz(self):
        reply = self.answer("space coaster")
        self.assertTrue(reply["_unmatched"])
        self.assertNotIn("Buzz", reply["text"])

    def test_distinctive_one_word_still_answers(self):
        self.assertIn(
            "Soarin' Around the World is at 30 minutes",
            self.answer("soarin over the world")["text"],
        )
        self.assertIn(
            "Big Thunder Mountain Railroad is at 35 minutes",
            self.answer("thunder")["text"],
        )
        self.assertIn(
            "Soarin' Around the World is at 30 minutes",
            self.answer("soarin")["text"],
        )

    # ---- ties and unsure matches --------------------------------------

    def test_space_tie_is_unsure_and_marks_the_reply_for_ai(self):
        reply = self.answer("space")
        self.assertTrue(reply["_unmatched"])
        self.assertTrue(reply["text"].startswith("I found more than one match:"))
        self.assertIn("Space Mountain", reply["text"])
        self.assertIn("Space Mountain", reply["suggestions"])

    def test_train_tie_is_unsure(self):
        reply = self.answer("train")
        self.assertTrue(reply["_unmatched"])
        self.assertIn("Wildlife Express Train", reply["text"])
        self.assertIn("Seven Dwarfs Mine Train", reply["text"])
        self.assertEqual(len(reply["suggestions"]), 2)

    def test_close_scores_are_unsure(self):
        reply = self.answer("wait for the big ride")
        self.assertTrue(reply["_unmatched"])
        self.assertIn("Big Thunder Mountain Railroad", reply["text"])
        self.assertIn("Finding Nemo", reply["text"])

    def test_space_coaster_goes_to_ai_then_rules(self):
        with mock.patch.dict(
            os.environ,
            {"GROQ_API_KEY": "", "GEMINI_API_KEY": "gem-key", "GEMINI_MODEL": ""},
        ):
            with mock.patch.object(
                ai,
                "parse_question",
                AsyncMock(return_value="How long is the wait for Space Mountain?"),
            ) as parse:
                reply = asyncio.run(answers.respond("space coaster", {}))
        parse.assert_awaited_once()
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertEqual(reply["ai"], {"provider": "gemini", "model": "gemini-3.5-flash-lite"})

    def test_space_tie_goes_to_ai_first(self):
        with mock.patch.dict(
            os.environ,
            {"GROQ_API_KEY": "", "GEMINI_API_KEY": "gem-key", "GEMINI_MODEL": ""},
        ):
            with mock.patch.object(
                ai,
                "parse_question",
                AsyncMock(return_value="How long is the wait for Space Mountain?"),
            ) as parse:
                reply = asyncio.run(answers.respond("space", {}))
        parse.assert_awaited_once()
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])

    def test_ai_failure_keeps_the_ride_list(self):
        with mock.patch.dict(
            os.environ,
            {"GROQ_API_KEY": "", "GEMINI_API_KEY": "gem-key", "GEMINI_MODEL": ""},
        ):
            with mock.patch.object(ai, "parse_question", AsyncMock(return_value=None)):
                reply = asyncio.run(answers.respond("space", {}))
        self.assertTrue(reply["text"].startswith("I found more than one match:"))
        self.assertNotIn("ai", reply)

    # ---- a named park settles an unsure match -------------------------

    def test_space_at_magic_kingdom_gives_space_mountain(self):
        reply = self.answer("space at magic kingdom")
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])
        self.assertFalse(reply.get("_unmatched", False))

    def test_space_at_epcot_gives_mission_space(self):
        reply = self.answer("space at epcot")
        self.assertIn("Mission: SPACE is at 20 minutes", reply["text"])
        self.assertFalse(reply.get("_unmatched", False))

    def test_train_at_magic_kingdom_gives_mine_train(self):
        reply = self.answer("train at magic kingdom")
        self.assertIn("Seven Dwarfs Mine Train is at 75 minutes", reply["text"])

    def test_full_name_keeps_its_own_park(self):
        reply = self.answer("space mountain at epcot")
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])

    # ---- ride hours come from the park --------------------------------

    def test_ride_close_time_answers_park_hours(self):
        for question in (
            "what time does Space Mountain close",
            "when does space mountain close",
            "space mountain hours",
            "what time does space mountain open",
        ):
            reply = self.answer(question)
            self.assertRegex(reply["text"], r"Magic Kingdom is open 9:00 AM to 11:00 PM")
            self.assertIn("Ride hours at Magic Kingdom follow the park.", reply["text"])
            self.assertEqual(reply["blocks"][0]["title"], "Park hours — Space Mountain")

    def test_is_the_ride_open_now_still_gives_its_wait(self):
        reply = self.answer("is space mountain open")
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])

    # ---- lunch is a weak food clue ------------------------------------

    def test_lunch_does_not_turn_a_ride_question_into_restaurants(self):
        reply = self.answer("which ride should we do after lunch to avoid long lines")
        self.assertTrue(reply["_unmatched"])
        self.assertNotIn("restaurant", reply["text"].lower())
        self.assertEqual(reply["context"].get("intent"), None)

    def test_food_question_still_lists_restaurants(self):
        reply = self.answer("what's open for lunch at magic kingdom")
        self.assertEqual(reply["context"].get("intent"), "restaurants")

    def test_ride_question_with_lunch_keeps_the_ride(self):
        reply = self.answer("is space mountain open at lunch")
        self.assertIn("Space Mountain is at 55 minutes", reply["text"])


if __name__ == "__main__":
    unittest.main()
