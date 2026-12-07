import sqlite3
import unittest

import corrections
import matching
import schema

DATE = "2026-10-20"


class CorrectionsTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        schema.init(self.conn)

    def tearDown(self):
        self.conn.close()

    def live(self, animal_id, species, weight, time, offals=None, **answers):
        cursor = self.conn.execute(
            "INSERT INTO measurements (order_of_slaughter, scan_code, station, weight, recorded_at)"
            " VALUES (0, ?, 'live', ?, ?)",
            (animal_id, weight, f"{DATE} {time}"),
        )
        answers["offals"] = offals
        columns = "".join(f", {step}" for step in answers)
        self.conn.execute(
            f"INSERT INTO animal_details (measurement_id, animal_id, species, recorded_at{columns})"
            f" VALUES (?, ?, ?, ?{', ?' * len(answers)})",
            (cursor.lastrowid, animal_id, species, f"{DATE} {time}", *answers.values()),
        )

    def hang(self, tag, weight, time):
        self.conn.execute(
            "INSERT INTO measurements (order_of_slaughter, scan_code, station, weight, recorded_at)"
            " VALUES (0, ?, 'hang', ?, ?)",
            (tag, weight, f"{DATE} {time}"),
        )

    def save(self, *changes):
        return corrections.save(self.conn, DATE, list(changes), matching.live_animals(self.conn, DATE))

    def animals(self):
        return matching.match_day(self.conn, DATE)["animals"]

    def day(self):
        """Two hogs, scanned in the wrong order, with their four halves."""
        self.live("2P", "PORK", 300, "12:00:00", firearm=0, sex="Gilt")
        self.live("1P", "PORK", 250, "12:01:00", firearm=0)
        for time, (tag, weight) in enumerate([("a", 90), ("b", 91), ("c", 110), ("d", 108)]):
            self.hang(tag, weight, f"12:1{time}:00")

    def test_without_corrections_nothing_changes(self):
        self.day()

        animals = self.animals()

        self.assertEqual([a["animal_id"] for a in animals], ["2P", "1P"])
        self.assertEqual(animals[0]["corrected"], {})
        self.assertFalse(animals[0]["added"])

    def test_values_are_corrected_and_scans_kept(self):
        self.day()

        self.save(
            {"animal_id": "1P", "field": "weight", "value": 255.5},
            {"animal_id": "1P", "field": "sex", "value": "Barrow"},
            {"animal_id": "2P", "field": "firearm", "value": True},
        )

        second_animal = self.animals()[1]
        self.assertEqual(second_animal["live"]["weight"], 255.5)
        self.assertEqual(second_animal["live"]["weights"], [250])
        self.assertEqual(second_animal["sex"], "Barrow")
        self.assertEqual(second_animal["corrected"], {"weight": 250, "sex": None})
        # Sex/type filled in by hand is no longer missing.
        self.assertNotIn("live scan sequence missing sex", second_animal["qa"])
        self.assertTrue(self.animals()[0]["firearm"])
        self.assertEqual(
            self.conn.execute("SELECT weight FROM measurements WHERE scan_code = '1P'").fetchall(),
            [(250,)],
        )

    def test_newest_correction_wins_and_null_goes_back_to_scan(self):
        self.day()

        self.save({"animal_id": "1P", "field": "weight", "value": 260})
        self.save({"animal_id": "1P", "field": "weight", "value": 270})
        self.assertEqual(self.animals()[1]["live"]["weight"], 270)

        self.save({"animal_id": "1P", "field": "weight", "value": None})
        self.assertEqual(self.animals()[1]["live"]["weight"], 250)
        self.assertEqual(self.animals()[1]["corrected"], {})

    def test_order_repairs_hang_tags(self):
        self.day()

        self.save({"field": "order", "value": ["1P", "2P"]})

        animals = self.animals()
        self.assertEqual([a["animal_id"] for a in animals], ["1P", "2P"])
        self.assertEqual([a["order"] for a in animals], [1, 2])
        self.assertEqual([h["scan_code"] for h in animals[0]["hang"]], ["a", "b"])
        self.assertEqual([h["scan_code"] for h in animals[1]["hang"]], ["c", "d"])

        self.save({"field": "order", "value": None})
        self.assertEqual([a["animal_id"] for a in self.animals()], ["2P", "1P"])

    def test_animal_scanned_after_order_saved_goes_last(self):
        self.day()
        self.save({"field": "order", "value": ["1P", "2P"]})
        self.live("3P", "PORK", 280, "12:30:00", firearm=0, sex="Gilt")

        self.assertEqual([a["animal_id"] for a in self.animals()], ["1P", "2P", "3P"])

    def test_missed_animal_is_added_with_its_values_in_place(self):
        self.day()

        self.save(
            {"animal_id": " 5b ", "field": "added", "value": True},
            {"animal_id": "5B", "field": "weight", "value": 1200},
            {"animal_id": "5B", "field": "sex", "value": "Steer"},
            {"field": "order", "value": ["2P", "5B", "1P"]},
        )

        animals = self.animals()
        added = animals[1]
        self.assertEqual([a["animal_id"] for a in animals], ["2P", "5B", "1P"])
        self.assertTrue(added["added"])
        self.assertEqual(added["species"], "BEEF")
        self.assertEqual(added["live"]["weight"], 1200)
        self.assertEqual([h["scan_code"] for h in added["hang"]], ["c", "d"])
        self.assertEqual([h["scan_code"] for h in animals[2]["hang"]], [])

        self.save({"animal_id": "5B", "field": "added", "value": None})
        self.assertEqual([a["animal_id"] for a in self.animals()], ["2P", "1P"])

    def test_bad_changes_save_nothing(self):
        self.day()

        bad = [
            {"animal_id": "9P", "field": "weight", "value": 200},
            {"animal_id": "1P", "field": "weight", "value": 0},
            {"animal_id": "1P", "field": "weight", "value": "250"},
            {"animal_id": "1P", "field": "dirty", "value": True},
            {"animal_id": "1P", "field": "sex", "value": "Steer"},
            {"animal_id": "1P", "field": "species", "value": "BEEF"},
            {"animal_id": "2P", "field": "added", "value": True},
            {"animal_id": "FIREARM", "field": "added", "value": True},
            {"field": "order", "value": ["1P", "1P"]},
            {"field": "order", "value": ["1P", "9P"]},
        ]

        for change in bad:
            with self.subTest(change=change), self.assertRaises(corrections.Invalid):
                self.save({"animal_id": "1P", "field": "weight", "value": 260}, change)

        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM corrections").fetchone(), (0,))

    def test_other_days_are_untouched(self):
        self.day()
        corrections.save(self.conn, "2026-10-21", [], [])
        self.save({"animal_id": "1P", "field": "weight", "value": 260})

        self.assertEqual(corrections.load(self.conn, "2026-10-21"), {"order": None, "animals": {}, "sequences": {}})

    def test_database_without_the_table_has_no_corrections(self):
        conn = sqlite3.connect(":memory:")

        self.assertEqual(corrections.load(conn, DATE), {"order": None, "animals": {}, "sequences": {}})

    def sequence_ids(self, animal_id):
        return [
            row[0]
            for row in self.conn.execute("SELECT id FROM animal_details WHERE animal_id = ? ORDER BY id", (animal_id,))
        ]

    def wrong_label_day(self):
        """
        Like 2026-12-07: 7B is weighed with no answers, then 6B's label
        is scanned by mistake and the answers go under it.
        """
        self.live("6B", "BEEF", 1316, "12:00:00", firearm=0, dirty=0, over_30_months=0, dairy=0, sex="Heifer", offals="L,H")
        self.live("7B", "BEEF", 1054, "12:10:00", offals="T")
        self.live("6B", "BEEF", 1054, "12:10:15", firearm=1, dirty=0, over_30_months=0, dairy=0, sex="Heifer", offals="L,H")

    def test_moved_sequence_takes_weight_and_answers_but_not_offals(self):
        self.wrong_label_day()
        accident = self.sequence_ids("6B")[1]

        self.save({"sequence_id": accident, "field": "animal_id", "value": "7b"})

        six, seven = self.animals()
        self.assertEqual(six["animal_id"], "6B")
        self.assertEqual(six["live"]["weights"], [1316])
        self.assertEqual(six["live"]["weight"], 1316)
        self.assertFalse(six["firearm"])
        self.assertEqual(six["offals"], ["L", "H"])
        self.assertNotIn("live reweighed 2 times", six["qa"])

        self.assertEqual(seven["live"]["weight"], 1054)
        self.assertTrue(seven["firearm"])
        self.assertEqual(seven["sex"], "Heifer")
        self.assertEqual(seven["offals"], ["T"])
        self.assertEqual(
            [(s["scanned_as"], s["in_use"]) for s in seven["live"]["sequences"]],
            [("7B", False), ("6B", True)],
        )

        # Moving it back to its own label undoes the move.
        self.save({"sequence_id": accident, "field": "animal_id", "value": "6B"})
        self.assertEqual(corrections.load(self.conn, DATE)["sequences"], {})
        self.assertEqual(self.animals()[0]["live"]["weight"], 1054)

    def test_changing_an_animal_id_moves_all_its_sequences(self):
        self.wrong_label_day()
        self.save({"field": "order", "value": ["7B", "6B"]})

        self.save(*({"sequence_id": i, "field": "animal_id", "value": "8B"} for i in self.sequence_ids("6B")))

        animals = self.animals()
        self.assertEqual([a["animal_id"] for a in animals], ["7B", "8B"])
        renamed = animals[1]
        self.assertEqual(renamed["live"]["weights"], [1316, 1054])
        # No scan of 8B's own label, so its offals aren't known.
        self.assertIsNone(renamed["offals"])
        self.assertFalse(renamed["live"]["offals_from_label"])

        self.save({"animal_id": "8B", "field": "offals", "value": ["L"]})
        self.assertEqual(self.animals()[1]["offals"], ["L"])

    def test_chosen_sequence_gives_its_answers_and_weight(self):
        self.wrong_label_day()
        first = self.sequence_ids("6B")[0]

        self.save({"animal_id": "6B", "field": "sequence", "value": first})

        six = self.animals()[0]
        self.assertEqual(six["live"]["weight"], 1316)
        self.assertFalse(six["firearm"])
        self.assertEqual([s["in_use"] for s in six["live"]["sequences"]], [True, False])

    def test_bad_moves_save_nothing(self):
        self.wrong_label_day()
        six = self.sequence_ids("6B")

        bad = [
            {"sequence_id": 999, "field": "animal_id", "value": "7B"},
            {"sequence_id": six[0], "field": "animal_id", "value": "7P"},
            {"sequence_id": six[0], "field": "sex", "value": "Cow"},
            {"animal_id": "7B", "field": "sequence", "value": six[0]},
            {"animal_id": "7B", "field": "offals", "value": ["ZZ"]},
        ]

        for change in bad:
            with self.subTest(change=change), self.assertRaises(corrections.Invalid):
                self.save(change)

        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM corrections").fetchone(), (0,))

    def test_editor_view(self):
        self.day()
        self.save({"animal_id": "1P", "field": "sex", "value": "Barrow"})

        view = corrections.editor_view(matching.match_day(self.conn, DATE), order_corrected=False)

        self.assertEqual([a["animal_id"] for a in view["animals"]], ["2P", "1P"])
        self.assertEqual(view["animals"][1]["answers"], {"firearm": False, "sex": "Barrow"})
        self.assertEqual(view["animals"][1]["corrected"], {"sex": None})
        self.assertEqual(view["animals"][0]["estimated_weight"], 306)
        self.assertEqual(view["sex_names"]["PORK"], ["Barrow", "Gilt", "Boar", "Sow"])


if __name__ == "__main__":
    unittest.main()
