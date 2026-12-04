"""
The fixed-width frame both scale indicators stream, and the live
station's rules for taking a weight from it (#54).

Both indicators send the same frame, about once a second:

    <STX><POL><WWWWWWW><UNIT><G/N><STATUS><CR><LF>

    STX      ASCII 02
    POL      space = positive, - = negative,
             ^ = overload, ] = underrange
    WWWWWWW  7-character weight field, right-aligned
    UNIT     L or l = pounds (the live MSI-8000HD sends a lowercase l);
             K = kilograms, T = tons, G = grams, O = ounces
    G/N      G = gross, N = net
    STATUS   space = stable, M = motion, I = invalid,
             O = over/under range

The live indicator follows each frame with an extra CR LF. An empty
live scale reads -2 lb:

    b'\\x02-      2lG \\r\\n\\r\\n'

The live station used to read whatever bytes were waiting and parse
them as a bare number, so two readings waiting together were saved as
one (1327 and 1327 became 13271327) and a read could cut a reading in
half. LiveFrames only ever parses whole lines.
"""

import logging

log = logging.getLogger("slaughter")

STX = "\x02"

# Heavier than any animal the live scale weighs, so a reading over it
# is a glitch to look into, not a weight to save.
MAX_LIVE_WEIGHT = 3000

# A line longer than this without a line ending isn't a frame: drop it
# rather than let the buffer grow, e.g. if the indicator's print
# string goes back to bare numbers.
MAX_LINE_BYTES = 64


def frame(weight, unit="L", status=" "):
    """A frame for weight, as the indicators send it (for fake scales and tests)."""
    polarity = "-" if weight < 0 else " "
    return f"{STX}{polarity}{abs(weight):>7g}{unit}G{status}\r\n"


def parse(raw, station_name):
    """
    The weight in one line of the stream, as a float, or None when the
    line isn't a stable gross reading in pounds. Negative and zero
    readings are returned: deciding what to do with them is up to the
    station. Blank lines and motion are ignored silently.
    """
    try:
        message = raw.decode("ascii")

    except UnicodeDecodeError:
        log.warning("%s: Non-ASCII scale data: %r", station_name, raw)

        return None

    # Remove only CR/LF, never .strip(): a trailing space is the
    # status, and means the reading is stable.
    message = message.rstrip("\r\n")

    if not message:
        return None

    if message[0] != STX:
        log.debug("%s: Scale frame missing STX: %r", station_name, raw)

        return None

    # POL, WEIGHT (7), UNIT, G/N, STATUS
    data = message[1:]

    if len(data) != 11:
        log.debug("%s: Scale frame unexpected length %d: %r", station_name, len(data), raw)

        return None

    polarity = data[0]
    weight_text = data[1:8]
    unit = data[8]
    gross_net = data[9]
    status = data[10]

    if polarity == " ":
        negative = False

    elif polarity == "-":
        negative = True

    elif polarity == "^":
        log.warning("%s: Scale reports overload.", station_name)

        return None

    elif polarity == "]":
        log.warning("%s: Scale reports underrange.", station_name)

        return None

    else:
        log.warning("%s: Scale frame unknown polarity: %r", station_name, polarity)

        return None

    # Motion is normal while an animal or carcass settles, and an
    # invalid reading passes too: wait for a stable one.
    if status in ("M", "I"):
        return None

    if status == "O":
        log.warning("%s: Scale reports over/under range.", station_name)

        return None

    if status != " ":
        log.warning("%s: Scale frame unknown status: %r", station_name, status)

        return None

    if unit not in ("L", "l"):
        log.warning("%s: Scale reading ignored because unit is %r, not pounds.", station_name, unit)

        return None

    if gross_net != "G":
        log.warning(
            "%s: Scale reading ignored because mode is %r, not gross.", station_name, gross_net
        )

        return None

    try:
        weight = float(weight_text.strip())

    except ValueError:
        log.warning("%s: Scale frame invalid weight field: %r", station_name, weight_text)

        return None

    return -weight if negative else weight


class LiveFrames:
    """
    The live scale's stream, read without waiting: bytes go in as they
    arrive, and only weights from whole lines come out, so a weight is
    never built from parts of two frames.
    """

    def __init__(self, station_name):
        self.station_name = station_name
        self.buffer = b""

    def lines(self, data):
        """The whole lines in data and anything buffered before it."""
        self.buffer += data
        *lines, self.buffer = self.buffer.split(b"\n")

        if len(self.buffer) > MAX_LINE_BYTES:
            log.warning(
                "%s: Dropped %d bytes of scale data with no line ending: %r",
                self.station_name,
                len(self.buffer),
                self.buffer[:MAX_LINE_BYTES],
            )

            self.buffer = b""

        return [line + b"\n" for line in lines]

    def weight(self, data):
        """
        The first weight in data that the live station should save, or
        None. Zero and negative readings (the empty scale reads -2 lb)
        and motion are skipped silently; a reading over MAX_LIVE_WEIGHT
        is refused with a warning.
        """
        for line in self.lines(data):
            weight = parse(line, self.station_name)

            if weight is None or weight <= 0:
                continue

            if weight > MAX_LIVE_WEIGHT:
                log.warning(
                    "%s: Refused %g lb - over %d lb, so not a live weight. Frame: %r",
                    self.station_name,
                    weight,
                    MAX_LIVE_WEIGHT,
                    line,
                )

                continue

            return weight

        return None
