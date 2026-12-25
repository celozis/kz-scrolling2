"""Автоматические проверки распознавания жестов без веб-камеры."""

import unittest

from gestures import Gestures, Thresholds


class GestureTests(unittest.TestCase):
    def setUp(self):
        self.g = Gestures()
        self.t = 0.0
        # Подаём стабильные углы, чтобы выполнить калибровку.
        for _ in range(12):
            self.step(2, -3)
        self.assertEqual(self.g.neutral, (2, -3))

    def step(self, pitch=2, yaw=-3, mode="feed", gap=0.1):
        """Имитирует один кадр с заданной позой и временным интервалом."""
        self.t += gap
        return self.g.observe((pitch, yaw), mode, self.t)

    def test_up_down_once_until_neutral(self):
        self.assertEqual(self.step(20).action, "next")
        self.assertIsNone(self.step(24).action)
        self.assertIsNone(self.step(-20).action)
        self.step()
        self.assertEqual(self.step(-16).action, "previous")

    def test_right_left(self):
        self.assertEqual(self.step(yaw=15).action, "open_comments")
        self.step()
        self.assertEqual(self.step(yaw=-21).action, "like")

    def test_diagonal_picks_dominant(self):
        self.assertEqual(self.step(24, 15).action, "next")

    def test_comments_are_proportional_and_do_not_like(self):
        self.step(mode="comments")
        slow = self.step(-3, mode="comments")
        fast = self.step(-17, mode="comments")
        self.assertGreater(slow.speed, 0)
        self.assertEqual(fast.speed, 1)
        self.assertGreater(fast.speed, slow.speed)
        self.assertGreater(self.step(-2, mode="comments").speed, 0)
        self.assertEqual(self.step(mode="comments").speed, 0)
        self.assertLess(self.step(12, mode="comments").speed, 0)
        self.assertIsNone(self.step(yaw=-25, mode="comments").action)
        self.step(mode="comments")
        self.assertEqual(self.step(yaw=18, mode="comments").action, "close_comments")

    def test_mode_change_requires_neutral(self):
        self.assertEqual(self.step(yaw=15).action, "open_comments")
        self.assertIsNone(self.step(yaw=15, mode="comments").action)
        self.assertEqual(self.step(-18, mode="comments").speed, 0)
        self.step(mode="comments")
        self.assertGreater(self.step(-18, mode="comments").speed, 0)

    def test_missing_face_and_long_gap_need_neutral(self):
        self.g.observe(None, "feed", self.t + 0.1)
        self.assertIsNone(self.step(24, gap=0.2).action)
        self.step()
        self.assertIsNone(self.step(24, gap=0.4).action)
        self.step()
        self.assertEqual(self.step(24).action, "next")

    def test_threshold_change_requires_neutral(self):
        self.g.set_thresholds(Thresholds(next_angle=10))
        self.assertIsNone(self.step(13).action)
        self.step()
        self.assertEqual(self.step(13).action, "next")

    def test_unstable_pose_cannot_calibrate(self):
        g = Gestures()
        # Чередуем сильно различающиеся углы: нейтраль не должна установиться.
        for i in range(40):
            g.observe((20 if i % 2 else 0, 0), "feed", i * 0.1)
        self.assertIsNone(g.neutral)

    def test_other_screen_never_acts(self):
        self.assertIsNone(self.step(25, mode="other").action)
        self.assertIsNone(self.step(25).action)


if __name__ == "__main__":
    unittest.main()
