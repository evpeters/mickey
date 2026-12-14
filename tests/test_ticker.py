"""Checks for the scrolling wait ticker order."""

import unittest

import data


def ride(name: str, wait: int | None, status: str = "OPERATING", kind: str = "ATTRACTION") -> dict:
    return {
        "id": name.lower().replace(" ", "-"),
        "name": name,
        "wait": wait,
        "status": status,
        "type": kind,
    }


def park(*rides: dict) -> dict:
    return {"rides": list(rides)}


class TickerTest(unittest.TestCase):
    def test_character_meets_and_shows_are_left_out(self):
        world = {
            "mk": park(
                ride("Space Mountain", 40),
                ride("Meet Mickey at Town Square Theater", 30, kind="SHOW"),
                ride("Festival of Fantasy Parade", 20, kind="SHOW"),
            )
        }
        self.assertEqual([row["name"] for row in data.ticker_rows(world, ["mk"])], ["Space Mountain"])

    def test_rides_without_a_wait_are_left_out(self):
        world = {"mk": park(ride("Open", 20), ride("Closed", None, "CLOSED"), ride("Down", None, "DOWN"))}
        self.assertEqual([row["name"] for row in data.ticker_rows(world, ["mk"])], ["Open"])

    def test_parks_in_order_and_longest_first_inside_each(self):
        world = {
            "mk": park(ride("Short", 5), ride("Long", 60), ride("Middle", 30)),
            "epcot": park(ride("Epcot ride", 45)),
            "ak": park(ride("Safari", 25)),
        }
        rows = data.ticker_rows(world, ["mk", "epcot", "ak"])
        self.assertEqual(
            [(row["name"], row["park"]) for row in rows],
            [("Long", "mk"), ("Middle", "mk"), ("Short", "mk"), ("Epcot ride", "epcot"), ("Safari", "ak")],
        )

    def test_equal_waits_fall_back_to_the_name(self):
        world = {"mk": park(ride("Zebra", 20), ride("Alpha", 20))}
        self.assertEqual([row["name"] for row in data.ticker_rows(world, ["mk"])], ["Alpha", "Zebra"])

    def test_a_missing_park_is_skipped(self):
        world = {"mk": park(ride("One", 10))}
        self.assertEqual([row["name"] for row in data.ticker_rows(world, ["epcot", "mk"])], ["One"])

    def test_default_park_order(self):
        world = {key: park(ride(key.upper(), 10)) for key in data.MAIN_PARKS}
        self.assertEqual([row["park"] for row in data.ticker_rows(world)], data.MAIN_PARKS)

    def test_every_wait_is_a_whole_number(self):
        world = {"mk": park({"id": "x", "name": "Ride", "wait": 25.0, "status": "OPERATING", "type": "ATTRACTION"})}
        self.assertEqual(data.ticker_rows(world, ["mk"])[0]["wait"], 25)


if __name__ == "__main__":
    unittest.main()
