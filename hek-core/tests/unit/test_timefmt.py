from __future__ import annotations

import unittest
from datetime import datetime

from hek_core.kernel.timefmt import format_display_time


class TimeFormatTests(unittest.TestCase):
    def test_formats_iso_timestamps_in_local_compact_format(self) -> None:
        expected = (
            datetime.fromisoformat("2026-12-27T00:00:00+00:00")
            .astimezone()
            .strftime("%Y-%m-%d %H:%M")
        )
        self.assertRegex(expected, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(format_display_time("2026-12-27T00:00:00Z"), expected)
        self.assertEqual(format_display_time("2026-12-27T00:00:00+00:00"), expected)
        self.assertEqual(format_display_time("2026-12-27T00:00:00"), expected)

    def test_missing_and_unparseable_values(self) -> None:
        self.assertEqual(format_display_time(None), "-")
        self.assertEqual(format_display_time(""), "-")
        self.assertEqual(format_display_time("  "), "-")
        self.assertEqual(format_display_time("legacy-value"), "legacy-value")


if __name__ == "__main__":
    unittest.main()
