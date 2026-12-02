import unittest

import matching
import usda_report


def live(animal_id, species, sex, weight, dairy=None, weights=None, missing=()):
    """A live scan shaped like matching.load_scans' output."""
    sequence = {
        "entry": 1,
        "in_use": True,
        "missing": list(missing),
    }
    return {
        "scan_code": animal_id,
        "weights": weights if weights is not None else ([] if weight is None else [weight]),
        "weight": weight,
        "sequences": [sequence],
        "species": species,
        "firearm": False,
        "dirty": False if species != "PORK" else None,
        "over_30_months": False if species == "BEEF" else None,
        "dairy": dairy if species == "BEEF" else None,
        "sex": sex,
        "offals": None,
    }


def hang(tag, weight):
    return {"scan_code": tag, "weights": [weight], "weight": weight, "sequences": []}


def report(live_scans, hang_scans):
    return usda_report.summary(matching.match(live_scans, hang_scans))


def species(result, name):
    return next(entry for entry in result["species"] if entry["species"] == name)


class UsdaReportTest(unittest.TestCase):
    def test_totals_by_species_and_sex(self):
        result = report(
            [
                live("1B", "BEEF", "Steer", 1200, dairy=False),
                live("2B", "BEEF", "Steer", 1300, dairy=False),
                live("3B", "BEEF", "Cow", 1400, dairy=True),
                live("4P", "PORK", "Gilt", 280),
            ],
            [
                hang("a", 360), hang("b", 360),
                hang("c", 390), hang("d", 390),
                hang("e", 400), hang("f", 400),
                hang("g", 100), hang("h", 100),
            ],
        )

        beef = species(result, "BEEF")
        self.assertEqual(
            [(group["name"], group["count"], group["live"], group["hang"]) for group in beef["groups"]],
            [("Cow (dairy)", 1, 1400, 800), ("Steer", 2, 2500, 1500)],
        )
        self.assertEqual((beef["total"]["count"], beef["total"]["live"], beef["total"]["hang"]), (3, 3900, 2300))

        pork = species(result, "PORK")
        self.assertEqual((pork["total"]["count"], pork["total"]["live"]), (1, 280))
        self.assertEqual(result["notes"], [])

    def test_missing_live_weight_is_noted_and_left_out_of_the_total(self):
        result = report(
            [live("1B", "BEEF", "Steer", 1200), live("2B", "BEEF", "Steer", None)],
            [hang("a", 360), hang("b", 360), hang("c", 390), hang("d", 390)],
        )

        total = species(result, "BEEF")["total"]
        self.assertEqual((total["live"], total["live_count"], total["count"]), (1200, 1, 2))
        self.assertEqual(total["hang"], 1500)
        self.assertEqual(usda_report.format_total(total["live"], total["live_count"], total["count"]), "1,200 (1 of 2)")
        self.assertEqual(result["notes"], [{"animal_id": "2B", "notes": ["No live weight"]}])

    def test_missing_sex_gets_its_own_row_and_a_note(self):
        result = report([live("1L", "LAMB", None, 120, missing=["sex"])], [hang("a", 60)])

        lamb = species(result, "LAMB")
        self.assertEqual(lamb["groups"][0]["name"], "Sex/type not scanned")
        self.assertEqual(result["notes"], [{"animal_id": "1L", "notes": ["No sex/type scanned"]}])

    def test_other_qa_flags_stay_off_the_page(self):
        # A missed live scan leaves hang tags over and shifts the yields,
        # and a step other than sex/type is skipped: none of it is noted.
        result = report(
            [
                live("1B", "BEEF", "Steer", 1200, missing=["dirty"]),
                live("2B", "BEEF", "Steer", 1200, weights=[1180, 1200]),
            ],
            [hang("a", 360), hang("b", 360), hang("c", 500), hang("d", 200), hang("e", 360)],
        )

        self.assertEqual(result["notes"], [])
        self.assertNotIn("Notes", usda_report.render("2026-11-25", result))

    def test_animal_id_never_scanned_counts_as_missing_everything(self):
        # 2B's ID was never scanned, so 3B gets its halves and 3B's are left over.
        result = report(
            [live("1B", "BEEF", "Steer", 1200), live("3B", "BEEF", "Heifer", 1100)],
            [hang("a", 360), hang("b", 360), hang("c", 380), hang("d", 380), hang("e", 330), hang("f", 330)],
        )

        unknown = species(result, "UNKNOWN")
        self.assertEqual(unknown["label"], "Species not known")
        self.assertEqual(
            [(group["name"], group["count"], group["live_count"], group["hang"]) for group in unknown["groups"]],
            [("Sex/type not scanned", 1, 0, 660)],
        )
        self.assertEqual(species(result, "BEEF")["total"]["hang"] + unknown["total"]["hang"], 2140)
        self.assertEqual(
            result["notes"],
            [{"animal_id": "2", "notes": ["No animal ID scanned", "No sex/type scanned", "No live weight"]}],
        )

    def test_notes_are_in_animal_number_order(self):
        result = report(
            [live("5B", "BEEF", None, 1200, missing=["sex"]), live("3B", "BEEF", "Steer", None)],
            [hang("a", 360), hang("b", 360), hang("c", 360), hang("d", 360)],
        )

        self.assertEqual([note["animal_id"] for note in result["notes"]], ["3B", "4", "5B"])

    def test_unfinished_animal_counts_the_hang_weight_so_far(self):
        result = report([live("1B", "BEEF", "Steer", 1200)], [hang("a", 360)])

        self.assertEqual(species(result, "BEEF")["total"]["hang"], 360)
        self.assertEqual(result["notes"], [])

    def test_page_renders_and_escapes(self):
        page = usda_report.render("2026-11-25", report([live("<b>", "BEEF", "Steer", None)], []))

        self.assertIn("USDA Summary for 2026-11-25", page)
        self.assertIn("&lt;b&gt;", page)
        self.assertNotIn("<b>", page)
        self.assertIn('type="date"', page)

    def test_empty_day(self):
        page = usda_report.render("2026-11-25", report([], []))

        self.assertIn("No animals scanned on 2026-11-25.", page)


if __name__ == "__main__":
    unittest.main()
