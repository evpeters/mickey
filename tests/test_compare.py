"""Checks for the Ride Compare answer."""

import asyncio
import unittest
from unittest import mock

import answers


def ride(ride_id: str, name: str, park: str, wait: int | None = None, status: str = "OPERATING") -> dict:
    return {
        "id": ride_id,
        "name": name,
        "park": park,
        "type": "ATTRACTION",
        "status": status,
        "wait": wait,
        "aliases": [name.lower()],
    }


POOL = [
    ride("sm", "Space Mountain", "mk"),
    ride("btm", "Big Thunder Mountain Railroad", "mk"),
    ride("7d", "Seven Dwarfs Mine Train", "mk"),
    ride("fop", "Avatar Flight of Passage", "ak"),
]


def world(sm_wait: int | None = 55, btm_wait: int | None = 35) -> dict:
    return {
        "mk": {
            "key": "mk",
            "name": "Magic Kingdom",
            "rides": [
                ride("sm", "Space Mountain", "mk", sm_wait),
                ride("btm", "Big Thunder Mountain Railroad", "mk", btm_wait),
                ride("7d", "Seven Dwarfs Mine Train", "mk", 75),
            ],
            "stats": {"median": 45},
        },
        "ak": {
            "key": "ak",
            "name": "Animal Kingdom",
            "rides": [ride("fop", "Avatar Flight of Passage", "ak", 85)],
            "stats": {"median": 30},
        },
    }


class CompareDetectTests(unittest.TestCase):
    def test_or_question_finds_both_rides_in_order(self):
        found = answers.find_compare_rides("Space Mountain or Big Thunder?", POOL)
        self.assertEqual([r["id"] for r in found], ["sm", "btm"])

    def test_compare_word_with_and_finds_both_rides(self):
        found = answers.find_compare_rides("compare Space Mountain and Big Thunder", POOL)
        self.assertEqual({r["id"] for r in found}, {"sm", "btm"})

    def test_plain_ride_question_is_not_a_compare(self):
        self.assertEqual(answers.find_compare_rides("How long is Space Mountain?", POOL), [])

    def test_vs_chain_keeps_three_rides(self):
        found = answers.find_compare_rides("Space Mountain vs Big Thunder vs Seven Dwarfs", POOL)
        self.assertEqual([r["id"] for r in found], ["sm", "btm", "7d"])


class CompareAnswerTests(unittest.TestCase):
    def setUp(self):
        async def pool():
            return POOL

        async def live():
            return world()

        for name, fn in (("ride_pool", pool), ("world_live", live)):
            patcher = mock.patch.object(answers, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, text: str) -> dict:
        return asyncio.run(answers._answer(text, {}))

    def test_shorter_ride_comes_first_and_gets_the_pick(self):
        reply = self.ask("Space Mountain or Big Thunder?")
        block = reply["blocks"][0]
        self.assertEqual(block["type"], "compare")
        self.assertEqual([r["name"] for r in block["rows"]], ["Big Thunder Mountain Railroad", "Space Mountain"])
        self.assertEqual(block["rows"][0]["wait"], 35)
        self.assertTrue(block["rows"][0]["highlight"])
        self.assertEqual(block["rows"][0]["diff"], "20 min less")
        self.assertEqual(block["pick"]["name"], "Big Thunder Mountain Railroad")
        self.assertIn("20 min shorter", reply["text"])
        self.assertEqual(reply["context"]["intent"], "compare_rides")

    def test_tie_has_no_pick(self):
        async def tied():
            return world(40, 40)

        with mock.patch.object(answers, "world_live", tied):
            reply = self.ask("Space Mountain or Big Thunder?")
        block = reply["blocks"][0]
        self.assertIsNone(block["pick"])
        self.assertIn("tied at 40 min", reply["text"])
        self.assertFalse(any(r["highlight"] for r in block["rows"]))

    def test_down_ride_shows_down_status(self):
        data = world(55, None)
        data["mk"]["rides"][1]["status"] = "DOWN"
        reply = asyncio.run(answers.answer_compare_rides(POOL[:2], data, {}))
        rows = reply["blocks"][0]["rows"]
        self.assertIsNone(rows[1]["wait"])
        self.assertEqual(rows[1]["status"], "Down")
        self.assertIsNone(reply["blocks"][0]["pick"])

    def test_mixed_parks_keep_each_park_tag(self):
        reply = self.ask("Flight of Passage or Space Mountain?")
        rows = reply["blocks"][0]["rows"]
        # Shortest wait comes first: Space Mountain 55 in MK, then Flight 85 in AK.
        self.assertEqual([r["parkKey"] for r in rows], ["mk", "ak"])


if __name__ == "__main__":
    unittest.main()
