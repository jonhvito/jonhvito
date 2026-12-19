"""Testes unitarios para o gerador de SVGs animados de atividade."""

from __future__ import annotations

import datetime as dt
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_activity_svg as gen  # noqa: E402


def make_payload(weekly_counts: list[int], start_date: str = "2025-12-14") -> dict:
    cur = dt.date.fromisoformat(start_date)
    weeks = []
    total = 0
    for count in weekly_counts:
        days = []
        for wd in range(7):
            c = count if wd == 0 else 0
            total += c
            days.append(
                {
                    "date": cur.isoformat(),
                    "contributionCount": c,
                    "weekday": (cur.weekday() + 1) % 7,  # GitHub: 0=Dom..6=Sab
                }
            )
            cur += dt.timedelta(days=1)
        weeks.append({"contributionDays": days})
    return {
        "data": {
            "user": {
                "contributionsCollection": {
                    "contributionCalendar": {
                        "totalContributions": total,
                        "weeks": weeks,
                    }
                }
            }
        }
    }


class TestGenerateActivitySvg(unittest.TestCase):
    def test_nice_max(self) -> None:
        self.assertEqual(gen.nice_max(0), 10)
        self.assertEqual(gen.nice_max(7), 10)
        self.assertEqual(gen.nice_max(18), 20)
        self.assertEqual(gen.nice_max(31), 40)
        self.assertEqual(gen.nice_max(82), 100)
        self.assertEqual(gen.nice_max(119), 120)
        self.assertEqual(gen.nice_max(250), 250)
        self.assertEqual(gen.nice_max(251), 300)
        self.assertEqual(gen.nice_max(540), 600)

    def test_compute_sma_trailing_window(self) -> None:
        values = [0, 4, 8, 12, 16, 0]
        expected = [0.0, 2.0, 4.0, 6.0, 10.0, 9.0]
        self.assertEqual(gen.compute_sma(values, window=4), expected)

    def test_monotone_cubic_clamps_overshoot_on_sharp_spike(self) -> None:
        y_min, y_max = 132.0, 240.0
        points = [
            (60.0, 240.0),
            (100.0, 240.0),
            (140.0, 132.9),
            (180.0, 240.0),
            (220.0, 240.0),
        ]
        path_d, length = gen.monotone_cubic_path(points, y_min=y_min, y_max=y_max)
        self.assertGreater(length, 160.0)
        nums = [float(x) for x in re.findall(r"-?\d+\.\d+", path_d)]
        y_coords = nums[1::2]
        self.assertTrue(all(y_min <= y <= y_max for y in y_coords), f"Y fora dos limites: {y_coords}")

    def test_brazilian_formatting_and_weekday_order(self) -> None:
        self.assertEqual(gen.fmt_int(1234), "1.234")
        self.assertEqual(gen.fmt_dec(13.54), "13,5")
        self.assertEqual(gen.fmt_month_year_short("2026-09-27"), "set/26")

        payload = {
            "data": {
                "user": {
                    "contributionsCollection": {
                        "contributionCalendar": {
                            "totalContributions": 28,
                            "weeks": [
                                {
                                    "contributionDays": [
                                        {"date": "2026-12-06", "contributionCount": 7, "weekday": 0},  # Dom
                                        {"date": "2026-12-07", "contributionCount": 1, "weekday": 1},  # Seg
                                        {"date": "2026-12-08", "contributionCount": 2, "weekday": 2},  # Ter
                                        {"date": "2026-12-09", "contributionCount": 3, "weekday": 3},  # Qua
                                        {"date": "2026-12-10", "contributionCount": 4, "weekday": 4},  # Qui
                                        {"date": "2026-12-11", "contributionCount": 5, "weekday": 5},  # Sex
                                        {"date": "2026-12-12", "contributionCount": 6, "weekday": 6},  # Sab
                                    ]
                                }
                            ],
                        }
                    }
                }
            }
        }
        stats = gen.parse_calendar(payload)
        self.assertEqual(stats["weekday_totals"], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(gen.WEEKDAYS_SHORT_PT[stats["top_day_idx"]], "Dom")
        self.assertEqual(stats["top_day_pct"], 25)

    def test_all_zero_calendar_is_safe_and_valid_xml(self) -> None:
        payload = make_payload([0] * 52)
        stats = gen.parse_calendar(payload)
        self.assertEqual(stats["total"], 0)
        self.assertEqual(stats["active_days"], 0)
        for theme in ("dark", "light"):
            svg = gen.render_svg(stats, theme)
            root = ET.fromstring(svg)
            self.assertEqual(root.attrib["viewBox"], "0 0 900 288")
            self.assertIn("sem registro", svg)
            self.assertIn("Sem atividade no período", svg)
            self.assertNotIn('stroke-dasharray="3 4"', svg)

    def test_render_dark_and_light_svgs(self) -> None:
        counts = [0] * 40 + [4, 119, 60, 53, 52, 46, 2, 6, 4, 43, 70, 41, 49]
        payload = make_payload(counts)
        stats = gen.parse_calendar(payload)
        for theme in ("dark", "light"):
            svg = gen.render_svg(stats, theme)
            root = ET.fromstring(svg)
            self.assertEqual(root.attrib["width"], "900")
            self.assertEqual(root.attrib["height"], "288")
            self.assertEqual(root.attrib["viewBox"], "0 0 900 288")
            self.assertIn("@keyframes", svg)
            for kf in ("barWave", "dayWave", "travelPulse", "travelGlow", "pulseHalo"):
                self.assertIn(f"@keyframes {kf}", svg)
            self.assertIn("<animateMotion", svg)
            self.assertIn('repeatCount="indefinite"', svg)
            self.assertIn('keyPoints="0;1;1"', svg)
            self.assertNotIn("prefers-reduced-motion", svg)
            self.assertNotIn("CDATA", svg)
            self.assertIn("549", svg)
            self.assertIn("últ. 4 sem.", svg)
            self.assertIn('stroke-dasharray="3 4"', svg)
            self.assertIn("média ", svg)
            self.assertIn("13 dias", svg)
            self.assertIn("119", svg)
            self.assertIn("pico 119", svg)
            self.assertIn("Por dia da semana", svg)


if __name__ == "__main__":
    unittest.main()
