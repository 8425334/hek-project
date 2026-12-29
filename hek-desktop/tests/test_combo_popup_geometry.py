"""下拉弹层定位：向下/向上翻转与屏幕边界收敛。"""
from __future__ import annotations

import unittest

from PySide6.QtCore import QRect, QSize

from hek_desktop.ui.widgets import compute_popup_geometry


class ComputePopupGeometryTest(unittest.TestCase):
    def test_opens_down_when_space_below_is_enough(self) -> None:
        anchor = QRect(200, 100, 220, 32)
        geometry, direction = compute_popup_geometry(
            anchor, QSize(220, 180), QRect(0, 0, 1200, 800)
        )
        self.assertEqual(direction, "down")
        self.assertEqual(geometry.top(), anchor.bottom() + 1 + 4)
        self.assertEqual(geometry.width(), 220)

    def test_flips_up_near_bottom_edge(self) -> None:
        anchor = QRect(200, 740, 220, 32)
        geometry, direction = compute_popup_geometry(
            anchor, QSize(220, 240), QRect(0, 0, 1200, 800)
        )
        self.assertEqual(direction, "up")
        self.assertEqual(geometry.bottom(), anchor.top() - 4 - 1)
        self.assertGreaterEqual(geometry.top(), 0)

    def test_clamps_height_and_width_into_available_screen(self) -> None:
        anchor = QRect(1150, 300, 220, 32)
        geometry, _direction = compute_popup_geometry(
            anchor, QSize(220, 3000), QRect(0, 0, 1200, 800)
        )
        self.assertLessEqual(geometry.height(), 800 - 12)
        self.assertLessEqual(geometry.right(), 1200 - 6)

    def test_prefers_side_with_more_space_when_neither_fits(self) -> None:
        # 上下都放不下完整列表时，选择空间更大的一侧展开。
        anchor = QRect(100, 60, 180, 28)
        geometry, direction = compute_popup_geometry(
            anchor, QSize(180, 400), QRect(0, 0, 400, 260)
        )
        self.assertEqual(direction, "down")
        self.assertGreater(geometry.height(), 0)


if __name__ == "__main__":
    unittest.main()
