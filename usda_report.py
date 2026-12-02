"""
A day's slaughter totals for the USDA inspector: how many animals of
each species and sex/type, and their total live and hang weights.

Live weights are the scale readings as recorded. Hogs and lambs are
bled before they are weighed, so their live weight is without blood;
the blood estimate other pages show (#66) is left out here.

The notes are kept to the two scans that can be missed and change the
totals: an animal with no sex/type scanned, and one with no live
weight. A live total that is short says how many animals it covers.
Hang weights can't be missed (a hang tag is only saved with a weight),
so other checks from matching.py stay off this page on purpose.

An animal whose ID was never scanned at live shows up as a gap in the
day's animal numbers. Each gap counts as one head with its ID, sex/type
and live weight missing, under "Species not known" since only the ID
says the species. The hang tags left over once every scanned animal
has its tags are most likely its carcass, so their weight is added
there, which keeps the day's hang total whole. With no gap to add them
to, they're left off.
"""

import html

import weight_slip

SPECIES_ORDER = ["BEEF", "PORK", "LAMB"]
SPECIES_NAMES = {"BEEF": "Beef", "PORK": "Hogs", "LAMB": "Lambs and goats"}
UNSCANNED_SEX = "Sex/type not scanned"


def group_name(animal):
    """The sex/type row an animal counts under."""
    if animal["sex"] is None:
        return UNSCANNED_SEX

    if animal["species"] == "BEEF" and animal["sex"] == "Cow" and animal["dairy"]:
        return "Cow (dairy)"

    return animal["sex"]


def hang_total(animal):
    """The animal's hang weights so far, added together."""
    return sum(scan["weight"] for scan in animal["hang"] if scan["weight"] is not None)


def new_group(name):
    return {"name": name, "count": 0, "live": 0.0, "live_count": 0, "hang": 0.0}


def add(group, animal):
    group["count"] += 1
    group["hang"] += hang_total(animal)

    live = animal["live"]["weight"]

    if live is not None:
        group["live"] += live
        group["live_count"] += 1


def unscanned_animal(number):
    """A gap in the day's animal numbers, shaped like a matched animal."""
    return {
        "animal_id": str(number),
        "id_scanned": False,
        "species": None,
        "sex": None,
        "dairy": None,
        "live": {"weight": None},
        "hang": [],
    }


def notes_for(animal):
    """What's missing from an animal's live scans, if anything."""
    notes = []

    if animal.get("id_scanned") is False:
        notes.append("No animal ID scanned")

    if animal["sex"] is None:
        notes.append("No sex/type scanned")

    if animal["live"]["weight"] is None:
        notes.append("No live weight")

    return notes


def summary(match_result):
    """
    Totals by species and sex/type, plus notes, for a day's matches
    (see matching.match_day).
    """
    species_groups = {}
    notes = []

    animals = list(match_result["animals"])
    numbers = {weight_slip.animal_number(animal["animal_id"]) for animal in animals} - {None}

    if numbers:
        animals += [
            unscanned_animal(number)
            for number in range(min(numbers), max(numbers) + 1)
            if number not in numbers
        ]

    for animal in animals:
        species = animal["species"] or "UNKNOWN"
        entry = species_groups.setdefault(species, {"total": new_group("Total"), "groups": {}})
        name = group_name(animal)

        add(entry["groups"].setdefault(name, new_group(name)), animal)
        add(entry["total"], animal)

        if missing := notes_for(animal):
            notes.append({"animal_id": animal["animal_id"], "notes": missing})

    leftover = match_result["unmatched_hang"]

    # With no gap there's no head to put the weight under, so it stays
    # off rather than showing hang weight for zero animals.
    if leftover and "UNKNOWN" in species_groups and species_groups["UNKNOWN"]["groups"].get(UNSCANNED_SEX):
        entry = species_groups.setdefault("UNKNOWN", {"total": new_group("Total"), "groups": {}})
        leftover_weight = sum(scan["weight"] for scan in leftover if scan["weight"] is not None)

        for group in [entry["groups"].setdefault(UNSCANNED_SEX, new_group(UNSCANNED_SEX)), entry["total"]]:
            group["hang"] += leftover_weight

    # Animal-number order, so a missing ID sits where it belongs.
    notes.sort(key=lambda note: (weight_slip.animal_number(note["animal_id"]) is None, weight_slip.animal_number(note["animal_id"]) or 0))

    order = SPECIES_ORDER + sorted(set(species_groups) - set(SPECIES_ORDER))

    species = [
        {
            "species": name,
            "label": SPECIES_NAMES.get(name, "Species not known"),
            "groups": sorted(species_groups[name]["groups"].values(), key=lambda group: group["name"]),
            "total": species_groups[name]["total"],
        }
        for name in order
        if name in species_groups
    ]

    return {"species": species, "notes": notes}


def format_total(weight, have, count):
    """A summed weight, with how many animals it covers when it's short."""
    if have == 0:
        return "—"

    text = f"{weight:,.1f}".rstrip("0").rstrip(".")

    if have < count:
        text += f" ({have} of {count})"

    return text


def render(date, report):
    """The /usda page."""
    escape = html.escape

    def row(group, css=""):
        return (
            f'<tr class="{css}"><td>{escape(group["name"])}</td>'
            f'<td class="number">{group["count"]}</td>'
            f'<td class="number">{format_total(group["live"], group["live_count"], group["count"])}</td>'
            f'<td class="number">{format_total(group["hang"], group["count"], group["count"])}</td></tr>'
        )

    tables = "".join(
        f"<h2>{escape(entry['label'])}</h2>"
        "<table><thead><tr><th>Sex/type</th><th class=\"number\">Head</th>"
        "<th class=\"number\">Live weight (lb)</th><th class=\"number\">Hang weight (lb)</th></tr></thead><tbody>"
        + "".join(row(group) for group in entry["groups"])
        + row(entry["total"], "total")
        + "</tbody></table>"
        for entry in report["species"]
    )

    if not report["species"]:
        tables = f'<p class="secondary-text">No animals scanned on {escape(date)}.</p>'

    animal_notes = "".join(
        f"<tr><td>{escape(note['animal_id'])}</td><td>{escape(', '.join(note['notes']))}</td></tr>"
        for note in report["notes"]
    )

    notes = ""

    if animal_notes:
        notes = (
            "<h2>Notes</h2>"
            '<table><thead><tr><th>Animal ID</th><th>Missing</th></tr></thead>'
            f"<tbody>{animal_notes}</tbody></table>"
        )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>USDA Summary {escape(date)}</title>
<style>
  @import url("https://fonts.googleapis.com/css2?family=Jost:wght@400;500;600&display=swap");
  :root {{
    --green: #6f7e67;
    --black: #2c2c2c;
    --brown: #865f50;
    --action: #4b9b4f;
    --action-border: #009b07;
  }}
  body {{ font-family: "Jost", system-ui, sans-serif; color: var(--black); margin: 1em; font-size: 1.4rem; }}
  .secondary-text {{ color: var(--brown); }}
  button {{
    font: inherit; padding: 0.5em 1em; background: var(--action); color: #fff;
    border: 1px solid var(--action-border); border-radius: 4px; cursor: pointer;
  }}
  form {{ display: flex; gap: 0.75em; align-items: center; flex-wrap: wrap; margin-bottom: 1em; }}
  table {{ border-collapse: collapse; margin-bottom: 1em; }}
  th, td {{ padding: 0.25em 0.6em; border-bottom: 1px solid #ddd; text-align: left; }}
  th {{ font-weight: 600; }}
  .number {{ text-align: right; white-space: nowrap; }}
  tr.total td {{ font-weight: 600; border-top: 2px solid var(--black); }}
  @media print {{ form {{ display: none; }} }}
</style>
</head>
<body>
<h1>USDA Summary for {escape(date)}</h1>
<p class="secondary-text">Live weights are as weighed; hogs and lambs are weighed after bleeding. Hang weight is both halves for beef and hogs, the whole carcass for lambs. A live weight total marked "(n of m)" adds only the n animals with a live weight; see the notes below.</p>
<form method="get" action="/usda">
  <label>Slaughter day <input type="date" name="date" value="{escape(date)}"></label>
  <button type="submit">Show</button>
</form>
{tables}
{notes}
</body>
</html>
"""
