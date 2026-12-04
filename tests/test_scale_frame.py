import logging
import unittest

import scale_frame

# Captured from /dev/ttyS0 with the live scale empty.
EMPTY = b"\x02-      2lG \r\n\r\n"


def live(weight, status=" "):
    """A live frame as the MSI-8000HD sends it, extra CR LF included."""
    return (scale_frame.frame(weight, unit="l", status=status) + "\r\n").encode("ascii")


class ParseTest(unittest.TestCase):
    def parse(self, raw):
        return scale_frame.parse(raw, "test")

    def test_captured_empty_scale_frame_reads_minus_2(self):
        self.assertEqual(self.parse(EMPTY.split(b"\n")[0] + b"\n"), -2.0)

    def test_lowercase_and_uppercase_pounds(self):
        self.assertEqual(self.parse(b"\x02    1327lG \r\n"), 1327.0)
        self.assertEqual(self.parse(b"\x02    1327LG \r\n"), 1327.0)

    def test_motion_and_blank_lines_are_ignored_silently(self):
        with self.assertNoLogs("slaughter", level=logging.INFO):
            self.assertIsNone(self.parse(b"\x02    1327lGM\r\n"))
            self.assertIsNone(self.parse(b"\r\n"))

    def test_other_units_and_net_are_refused(self):
        with self.assertLogs("slaughter", level=logging.WARNING):
            self.assertIsNone(self.parse(b"\x02     602KG \r\n"))

        with self.assertLogs("slaughter", level=logging.WARNING):
            self.assertIsNone(self.parse(b"\x02    1327LN \r\n"))

    def test_frame_builder_matches_the_hang_scales_frame(self):
        # practice.py's fake IQ355+ sent exactly this before #54.
        self.assertEqual(scale_frame.frame(402), "\x02     402LG \r\n")
        self.assertEqual(scale_frame.frame(-5.5, status="M"), "\x02-    5.5LGM\r\n")


class LiveFramesTest(unittest.TestCase):
    def setUp(self):
        self.frames = scale_frame.LiveFrames("live")

    def test_two_frames_in_one_read_give_one_correct_weight(self):
        # 9/29 order 19 was saved as 13271327 when two readings arrived together.
        self.assertEqual(self.frames.weight(live(1327) + live(1327)), 1327.0)

    def test_frame_split_across_reads_is_put_back_together(self):
        data = live(1257)

        self.assertIsNone(self.frames.weight(data[:6]))
        self.assertEqual(self.frames.weight(data[6:]), 1257.0)

    def test_split_frame_never_joins_two_readings(self):
        first, second = live(1197), live(1140)

        self.assertEqual(self.frames.weight(first[:5]), None)
        self.assertEqual(self.frames.weight(first[5:] + second[:7]), 1197.0)
        self.assertEqual(self.frames.weight(second[7:]), 1140.0)

    def test_empty_scale_and_motion_do_not_use_up_the_scan(self):
        with self.assertNoLogs("slaughter", level=logging.INFO):
            self.assertIsNone(self.frames.weight(EMPTY))
            self.assertIsNone(self.frames.weight(EMPTY + live(0)))
            self.assertIsNone(self.frames.weight(live(1180, "M") + live(1250, "M")))

        self.assertEqual(self.frames.weight(live(1257)), 1257.0)

    def test_first_good_weight_after_skipped_ones_in_the_same_read(self):
        data = EMPTY + live(1250, "M") + live(1257) + live(1260)

        self.assertEqual(self.frames.weight(data), 1257.0)

    def test_over_3000_lb_is_refused_with_a_warning(self):
        with self.assertLogs("slaughter", level=logging.WARNING) as logs:
            self.assertIsNone(self.frames.weight(live(5000)))

        self.assertIn("Refused 5000 lb", logs.output[0])

        with self.assertLogs("slaughter", level=logging.WARNING):
            self.assertIsNone(self.frames.weight(live(3001)))

        self.assertEqual(self.frames.weight(live(3000)), 3000.0)

    def test_bare_numbers_with_no_line_ending_are_dropped_with_a_warning(self):
        # The print string before #54: nothing to split on.
        with self.assertLogs("slaughter", level=logging.WARNING) as logs:
            for _ in range(20):
                self.assertIsNone(self.frames.weight(b"1327"))

        # 17 reads pass 64 bytes, so the buffer is dropped once and
        # holds the last 3 reads.
        self.assertEqual(len(logs.output), 1)
        self.assertIn("no line ending", logs.output[0])
        self.assertEqual(self.frames.buffer, b"1327" * 3)

    def test_lines_keeps_the_stream_in_step_while_no_scan_waits(self):
        data = live(1257)

        self.frames.lines(data + data[:4])

        self.assertEqual(self.frames.weight(data[4:]), 1257.0)


if __name__ == "__main__":
    unittest.main()
