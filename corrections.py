"""
Hand corrections to a day's live animals, made on the /edit page.

Scans are never changed: every scan, weight and scan sequence stays in
the database as recorded. A correction is a row of its own that says
what an animal's value should be instead, and matching.match_day
applies the corrections on top of the scans. So every page that uses
matching (/matches, /weightslip, /usda, the live-station pages) shows
the corrected day, and the scanned values are still there to compare.

Each row corrects one field of one animal on one Indiana day:

    weight          the live weight in lb, as weighed (without blood
                    for hogs and lambs; pages still add the estimate)
    firearm, dirty, over_30_months, dairy
                    true or false
    sex             a sex/type name for the animal's species, like Steer
    offals          the offal codes, like ["L", "H"], [] for none
    sequence        the id of the scan sequence the animal's answers
                    (and weight, if it has one) come from, instead of
                    its most complete one
    added           true for an animal whose ID was never scanned; its
                    species comes from its ID, like a scan's
    order           the day's live animals in slaughter order, as a list
                    of animal IDs, with animal_id ''. Hang tags are
                    paired in this order, so moving an animal changes
                    which tags it gets.

A row with a sequence_id instead moves one scan sequence: field
animal_id, value the animal ID it belongs to, such as when the wrong
label was scanned. The sequence's weight and answers go with it, but
not its offals, which came from the label that was scanned (see
matching.use_best_sequence). Moving every sequence of an animal is how
its ID is changed.

value is JSON. Rows are only ever added: the newest row for a field
wins, and one with a NULL value undoes the field's corrections, back
to what was scanned.
"""

import datetime
import json

import scale_frame
import scan_sequence

YES_NO_FIELDS = list(scan_sequence.YES_NO_CODES)
ANIMAL_FIELDS = ["weight", *YES_NO_FIELDS, "sex", "offals", "sequence", "added"]
ORDER = "order"


def day(date):
    """An Indiana date (a date or YYYY-MM-DD) as stored: YYYY-MM-DD."""
    if isinstance(date, str):
        date = datetime.date.fromisoformat(date)

    return date.isoformat()


def has_table(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'corrections'").fetchone())


def load(conn, date):
    """
    The corrections in force for an Indiana date (YYYY-MM-DD):
    {"order": [animal IDs] or None, "animals": {animal_id: {field: value}},
    "sequences": {sequence id: animal ID it was moved to}}.
    """
    result = {"order": None, "animals": {}, "sequences": {}}
    date = day(date)

    # A database made before the /edit page has no corrections table
    # until shout.py starts and adds it.
    if not has_table(conn):
        return result

    rows = conn.execute(
        "SELECT animal_id, sequence_id, field, value FROM corrections"
        " WHERE slaughter_date = ? ORDER BY id",
        (date,),
    ).fetchall()

    latest = {}

    for animal_id, sequence_id, field, value in rows:
        latest[(animal_id, sequence_id, field)] = value

    for (animal_id, sequence_id, field), value in latest.items():
        if value is None:
            continue

        if sequence_id is not None:
            result["sequences"][sequence_id] = json.loads(value)
        elif field == ORDER:
            result["order"] = json.loads(value)
        else:
            result["animals"].setdefault(animal_id, {})[field] = json.loads(value)

    return result


def apply(live_scans, corrections):
    """
    Apply a day's corrections to its live scans (see matching.load_scans)
    and return them in slaughter order.

    Each scan gets "corrected", which maps each corrected field to the
    value that was scanned (None if it wasn't), and "added".
    """
    scans = {scan["scan_code"]: scan for scan in live_scans}

    for animal_id, fields in corrections["animals"].items():
        # An animal scanned after it was added by hand keeps its scans;
        # the corrections still apply to it.
        if fields.get("added") and animal_id not in scans:
            scans[animal_id] = {
                "scan_code": animal_id,
                "weights": [],
                "weight": None,
                "sequences": [],
                "species": scan_sequence.get_species(animal_id),
                **{field: None for field in [*YES_NO_FIELDS, "sex", "offals"]},
                "offals_from_label": False,
                "added": True,
            }

            live_scans.append(scans[animal_id])

    for scan in live_scans:
        scan.setdefault("added", False)
        scan["corrected"] = {}

        for field, value in corrections["animals"].get(scan["scan_code"], {}).items():
            if field == "added":
                continue

            # Already used by matching.load_scans to pick the sequence.
            if field == "sequence":
                scan["corrected"][field] = None
                continue

            scan["corrected"][field] = scan[field]
            scan[field] = value

    if corrections["order"] is None:
        return live_scans

    # Animals in the saved order come first, in that order. Any not in
    # it, like one scanned after the order was saved, follow in scan
    # order, which is where a new scan belongs.
    place = {animal_id: index for index, animal_id in enumerate(corrections["order"])}

    return sorted(live_scans, key=lambda scan: place.get(scan["scan_code"], len(place)))


class Invalid(ValueError):
    pass


def check_value(field, value, species):
    """Raise Invalid unless value is a valid correction of field for species."""
    if value is None:
        return

    if field == "weight":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Invalid("weight must be a number")

        if not 0 < value <= scale_frame.MAX_LIVE_WEIGHT:
            raise Invalid(f"weight must be more than 0 and at most {scale_frame.MAX_LIVE_WEIGHT} lb")

    elif field in YES_NO_FIELDS:
        if not isinstance(value, bool):
            raise Invalid(f"{field} must be true or false")

        if field not in scan_sequence.STEPS.get(species, []):
            raise Invalid(f"{field} doesn't apply to {species}")

    elif field == "sex":
        names = list(scan_sequence.SEX_CODES.get(species, {}).values())

        if value not in names:
            raise Invalid(f"sex/type for {species} must be one of {', '.join(names)}")

    elif field == "offals":
        if not isinstance(value, list) or not all(code in scan_sequence.OFFAL_CODES for code in value):
            raise Invalid(f"offals must be a list of codes from {', '.join(scan_sequence.OFFAL_CODES)}")

        if len(set(value)) != len(value):
            raise Invalid("offals lists a code twice")

    elif field == "sequence":
        if isinstance(value, bool) or not isinstance(value, int):
            raise Invalid("sequence must be a scan sequence id")

    elif field == "added":
        if value is not True:
            raise Invalid("added must be true, or null to remove")

    else:
        raise Invalid(f"unknown field {field}")


def save(conn, date, changes, live_scans):
    """
    Save a list of changes for an Indiana date, all or none:
    {"animal_id": ..., "field": ..., "value": ...} for an animal,
    {"sequence_id": ..., "field": "animal_id", "value": ...} to move a
    scan sequence, and {"field": "order", "value": [animal IDs]} for
    the order. A null value goes back to what was scanned.

    live_scans is the day's live scans with corrections applied (see
    matching.live_animals), to check that each change is for an animal
    of that day. Raises Invalid, saving nothing, if any change isn't.
    """
    date = day(date)
    species = {scan["scan_code"]: scan["species"] for scan in live_scans}
    sequences = {sequence["id"]: sequence for scan in live_scans for sequence in scan["sequences"]}
    owner = {sequence_id: sequence["animal_id"] for sequence_id, sequence in sequences.items()}
    rows = []

    if not all(isinstance(change, dict) for change in changes):
        raise Invalid("each change must be an object")

    # Moves first, so the animals they make can be corrected and
    # ordered in the same save.
    for change in changes:
        if "sequence_id" not in change:
            continue

        sequence = sequences.get(change["sequence_id"])

        if sequence is None:
            raise Invalid(f"scan sequence {change['sequence_id']} isn't on {date}")

        if change.get("field") != "animal_id":
            raise Invalid("a scan sequence can only be moved to another animal ID")

        animal_id = change.get("value")

        if animal_id is not None:
            animal_id = str(animal_id).strip().upper()

            if scan_sequence.get_species(animal_id) != sequence["species"]:
                raise Invalid(f"{animal_id or 'An empty ID'} isn't a {sequence['species']} animal ID like {sequence['scanned_as']}")

            # Back to its own label's ID is the same as undoing the move.
            if animal_id == sequence["scanned_as"]:
                animal_id = None

        owner[sequence["id"]] = animal_id or sequence["scanned_as"]
        species.setdefault(owner[sequence["id"]], sequence["species"])
        rows.append(("", sequence["id"], "animal_id", animal_id))

    # Animals added in this same save can be corrected and ordered too.
    for change in changes:
        if change.get("field") == "added" and change.get("value") is True:
            animal_id = str(change.get("animal_id", "")).strip().upper()
            change["animal_id"] = animal_id

            if not scan_sequence.get_species(animal_id):
                raise Invalid(f"{animal_id or 'An empty ID'} isn't an animal ID: it must end in B, P, or L")

            if animal_id in species:
                raise Invalid(f"{animal_id} is already on {date}")

            species[animal_id] = scan_sequence.get_species(animal_id)

    for change in changes:
        field = change.get("field")
        value = change.get("value")

        if "sequence_id" in change:
            continue

        if field == ORDER:
            if value is not None:
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    raise Invalid("order must be a list of animal IDs")

                if len(set(value)) != len(value):
                    raise Invalid("order lists an animal twice")

                if unknown := [item for item in value if item not in species]:
                    raise Invalid(f"order lists animals not on {date}: {', '.join(unknown)}")

            rows.append(("", None, field, value))
            continue

        animal_id = change.get("animal_id")

        if animal_id not in species:
            raise Invalid(f"{animal_id} isn't on {date}")

        if field not in ANIMAL_FIELDS:
            raise Invalid(f"unknown field {field}")

        check_value(field, value, species[animal_id])

        if field == "sequence" and value is not None and owner.get(value) != animal_id:
            raise Invalid(f"scan sequence {value} isn't {animal_id}'s")

        rows.append((animal_id, None, field, value))

    rows += keep_order_through_moves(conn, date, changes, sequences, owner)

    with conn:
        conn.executemany(
            "INSERT INTO corrections (slaughter_date, animal_id, sequence_id, field, value)"
            " VALUES (?, ?, ?, ?, ?)",
            [
                (date, animal_id, sequence_id, field, None if value is None else json.dumps(value))
                for animal_id, sequence_id, field, value in rows
            ],
        )

    return len(rows)


def keep_order_through_moves(conn, date, changes, sequences, owner):
    """
    The order row to save with a set of moves, if any. Without it, an
    animal ID that a move creates would fall to the end of a saved
    order: instead it takes the place of the animal its sequences came
    from, or the place after it if that animal keeps some sequences.
    """
    order = load(conn, date)["order"]

    if order is None or any(change.get("field") == ORDER for change in changes):
        return []

    owners = set(owner.values())
    new_order = []

    for animal_id in order:
        moved_out = sorted(
            {
                owner[sequence_id]
                for sequence_id, sequence in sequences.items()
                if sequence["animal_id"] == animal_id and owner[sequence_id] != animal_id
            }
            - set(order)
        )

        if animal_id in owners or not any(sequence["animal_id"] == animal_id for sequence in sequences.values()):
            new_order.append(animal_id)

        new_order += [moved for moved in moved_out if moved not in new_order]

    if new_order == order:
        return []

    return [("", None, ORDER, new_order)]


def editor_view(match_result, order_corrected):
    """
    What the /edit page shows for a day's matches (see
    matching.match_day). order_corrected says whether the order was
    changed by hand.
    """
    return {
        "order_corrected": order_corrected,
        "steps": [{"step": step, "label": scan_sequence.STEP_LABELS[step]} for step in scan_sequence.STEP_LABELS],
        "species_steps": scan_sequence.STEPS,
        "sex_names": {species: list(codes.values()) for species, codes in scan_sequence.SEX_CODES.items()},
        "offal_names": scan_sequence.OFFAL_CODES,
        "animals": [
            {
                "order": animal["order"],
                "animal_id": animal["animal_id"],
                "species": animal["species"],
                "added": animal["added"],
                "weight": animal["live"]["weight"],
                "estimated_weight": scan_sequence.estimate_with_blood(animal["species"], animal["live"]["weight"]),
                "answers": {step: animal[step] for step in scan_sequence.STEPS.get(animal["species"], [])},
                "corrected": animal["corrected"],
                "offals": animal["offals"],
                "offals_from_label": animal["live"].get("offals_from_label", True),
                "sequences": [
                    {
                        "id": sequence["id"],
                        "scanned_as": sequence["scanned_as"],
                        "recorded_at": sequence["recorded_at"],
                        "weight": sequence["weight"],
                        "answers": {step: sequence[step] for step in scan_sequence.STEPS.get(sequence["species"], [])},
                        "offals": sequence["offals"],
                        "in_use": sequence["in_use"],
                    }
                    for sequence in animal["live"]["sequences"]
                ],
                "hang": [{"tag": scan["scan_code"], "weight": scan["weight"]} for scan in animal["hang"]],
                "yield": (animal["checks"]["yield"] or {}).get("percent"),
                "qa": animal["qa"],
            }
            for animal in match_result["animals"]
        ],
        "unmatched_hang": [{"tag": scan["scan_code"], "weight": scan["weight"]} for scan in match_result["unmatched_hang"]],
    }
