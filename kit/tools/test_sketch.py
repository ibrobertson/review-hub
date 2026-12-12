#!/usr/bin/env python3
"""Unit and smoke tests for tools/sketch.py.

Run:
    python3 tools/test_sketch.py
    python3 -m unittest tools/test_sketch.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from PIL import Image  # noqa: E402
import sketch  # noqa: E402


class TestSketch(unittest.TestCase):
    def test_no_heavy_dependencies(self) -> None:
        for forbidden in ("matplotlib", "numpy", "cairo", "pycairo"):
            self.assertNotIn(forbidden, sys.modules, f"sketch.py must not import {forbidden}")

    def test_color_resolution(self) -> None:
        self.assertEqual(sketch.color("red"), sketch.RED)
        self.assertEqual(sketch.color("BG"), sketch.BG)
        self.assertEqual(sketch.color("#fff"), (255, 255, 255))
        self.assertEqual(sketch.color("#1a2b3c"), (0x1A, 0x2B, 0x3C))
        self.assertEqual(sketch.color("#1a2b3c80"), (0x1A, 0x2B, 0x3C, 0x80))
        self.assertEqual(sketch.color((10, 20, 30)), (10, 20, 30))
        self.assertIsNone(sketch.color(None))
        with self.assertRaises(ValueError):
            sketch.color("not-a-colour")

    def test_font_fallback_and_cache(self) -> None:
        f1 = sketch.font(18, bold=False)
        f2 = sketch.font(18, bold=False)
        fb = sketch.font(18, bold=True)
        self.assertIs(f1, f2)
        self.assertIsNotNone(fb)

    def test_clip_segment(self) -> None:
        # Fully inside
        self.assertEqual(sketch._clip_segment(1, 1, 2, 2, 0, 0, 5, 5), (1.0, 1.0, 2.0, 2.0))
        # Crosses top edge y=1.0
        clipped = sketch._clip_segment(0.0, 0.0, 2.0, 2.0, 0.0, 0.0, 4.0, 1.0)
        self.assertIsNotNone(clipped)
        assert clipped is not None
        self.assertAlmostEqual(clipped[2], 1.0)
        self.assertAlmostEqual(clipped[3], 1.0)
        # Completely outside
        self.assertIsNone(sketch._clip_segment(0.0, 2.0, 2.0, 3.0, 0.0, 0.0, 4.0, 1.0))

    def test_view2d_equal_aspect_and_yup(self) -> None:
        s = sketch.Sketch(400, 300)
        v = s.view((20, 20, 380, 280), (-2.0, 2.0), (-1.0, 3.0), y_up=True, aspect="equal")
        self.assertAlmostEqual(v.scale_x, v.scale_y)
        _, py_low = v.px(0.0, 0.0)
        _, py_high = v.px(0.0, 2.0)
        self.assertLess(py_high, py_low)  # y_up maps larger y to smaller pixel row

    def test_chart_timeline_view_and_table_save(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-sketch-") as tmp:
            out = Path(tmp) / "full.png"
            s = sketch.Sketch(900, 700, title="Unit Test Diagram", subtitle="All core widgets")
            tl = s.timeline((80, 100, 860, 160), (0.0, 2.0), tracks=("A", "B"))
            tl.band(0.0, 1.0, "band_blue", "phase 1", track="A")
            tl.band(0.5, 1.8, "band_green", "phase 2", track="B")
            tl.marker(1.0, "MARK", color="red")
            tl.ticks([0, 1, 2])

            ch = s.chart((80, 220, 460, 460), (0.0, 4.0), (0.0, 1.0), title="Chart", x_label="t", y_label="v", frame="box")
            ch.x_band(1.0, 2.0, "band_amber", "window")
            ch.y_band(0.0, 0.3, "band_green", "ok")
            ch.plot([(0.0, 0.1), (2.0, 0.8), (4.0, 1.5)], color="red", label="series")
            ch.scatter([(1.0, 0.4), (3.0, 0.6)], color="blue", label="pts")
            ch.x_ticks([0, 2, 4], secondary=lambda v: f"{int(v * 10)}m")
            ch.y_ticks([0.0, 0.5, 1.0], fmt="{:.1f}")
            ch.draw_frame()
            ch.legend(y=520, horizontal=True)

            v = s.view((510, 220, 860, 460), (-2, 2), (-2, 2), aspect="equal", title="View", bg="panel_bg")
            v.band_y(-2.0, -1.0, "water", label="water")
            v.circle((0, 0), 1.0, fill="band_red", outline="red")
            v.arrow((-1.5, 0), (-0.5, 0), color="blue")
            v.callout((0, 0), (0.8, 1.2), "hit\npoint", anchor="lm")
            v.dimension((1.2, -1.0), (1.2, 0.0), "1.0 m")
            v.border()

            s.table(80, 570, ("col1", "col2"), [("r1", "10"), ("r2", "20")], col_widths=(120, 120), header_bg="band_grey")
            saved = s.save(out, quiet=True)
            self.assertEqual(saved, out)
            ok, reason, size = sketch.verify_png(out)
            self.assertTrue(ok, reason)
            self.assertEqual(size, (900, 700))

    def test_verify_png_rejects_blank_and_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-sketch-blank-") as tmp:
            missing = Path(tmp) / "nope.png"
            ok, _, _ = sketch.verify_png(missing)
            self.assertFalse(ok)

            blank = Path(tmp) / "blank.png"
            Image.new("RGB", (200, 150), (250, 247, 240)).save(blank)
            ok, reason, _ = sketch.verify_png(blank)
            self.assertFalse(ok)
            self.assertIn("blank", reason)

    def test_cli_selftest_check_and_run(self) -> None:
        script = TOOLS_DIR / "sketch.py"
        with tempfile.TemporaryDirectory(prefix="test-sketch-cli-") as tmp:
            tmp_path = Path(tmp)
            # --self-test
            res = subprocess.run(
                [sys.executable, str(script), "--self-test", "--out", str(tmp_path)],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("SKETCH: PASS", res.stdout)

            # check on valid PNG
            png = tmp_path / "selftest.png"
            res_ok = subprocess.run(
                [sys.executable, str(script), "check", str(png)],
                capture_output=True, text=True,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout)
            self.assertIn("SKETCH: PASS", res_ok.stdout)

            # check on blank PNG fails cleanly
            blank = tmp_path / "blank.png"
            Image.new("RGB", (100, 100), (255, 255, 255)).save(blank)
            res_bad = subprocess.run(
                [sys.executable, str(script), "check", str(blank)],
                capture_output=True, text=True,
            )
            self.assertEqual(res_bad.returncode, 1)
            self.assertIn("SKETCH: FAIL", res_bad.stdout)

            # run subcommand executes a user script with tools/ on PYTHONPATH
            user_py = tmp_path / "demo.py"
            out_png = tmp_path / "demo.png"
            user_py.write_text(
                "import sys, sketch\n"
                "s = sketch.Sketch(320, 200, title='CLI Run')\n"
                "s.line((20, 100), (300, 100), color='blue', width=4)\n"
                "s.save(sys.argv[1])\n"
            )
            res_run = subprocess.run(
                [sys.executable, str(script), "run", str(user_py), str(out_png)],
                capture_output=True, text=True,
            )
            self.assertEqual(res_run.returncode, 0, res_run.stderr + res_run.stdout)
            self.assertIn("SKETCH: PASS", res_run.stdout)
            self.assertTrue(out_png.exists())

            # --self-test with invalid --out (regular file instead of directory) fails cleanly
            blocker = tmp_path / "not_a_dir"
            blocker.write_text("file")
            res_fail = subprocess.run(
                [sys.executable, str(script), "--self-test", "--out", str(blocker)],
                capture_output=True, text=True,
            )
            self.assertEqual(res_fail.returncode, 1)
            self.assertIn("SKETCH: FAIL", res_fail.stdout)
            self.assertEqual(res_fail.stderr, "")

    def test_dashed_polyline_non_binary_exact_terminates(self) -> None:
        s = sketch.Sketch(600, 120, bg="white")
        # Non-binary-exact dash/gap over a >400 px line previously stalled
        s.polyline([(20, 40), (520, 40)], color="ink", width=3, dashed=True, dash=10.3, gap=6.0)
        s.polyline([(20, 70), (260, 70), (520, 90)], color="red", width=2, dashed=True, dash=0.3, gap=0.7)
        s.polyline([(20, 100), (200, 100)], color="blue", width=2, dashed=True, dash=0.0, gap=5.0)
        s.polyline([(220, 100), (400, 100)], color="green", width=2, dashed=True, dash=8.0, gap=0.0)
        # Verify alternating ink and white pixels exist along y=40
        row = [s.img.getpixel((x, 40)) for x in range(25, 515)]
        self.assertTrue(any(px == sketch.INK for px in row), "expected dashed ink pixels")
        self.assertTrue(any(px == (255, 255, 255) for px in row), "expected gap background pixels")

    def test_zero_length_and_inverted_ranges_raise_value_error(self) -> None:
        s = sketch.Sketch(400, 300)
        box = (20, 20, 380, 280)
        # Zero-length spans
        with self.assertRaises(ValueError):
            s.chart(box, (1.0, 1.0), (0.0, 1.0))
        with self.assertRaises(ValueError):
            s.chart(box, (0.0, 1.0), (2.0, 2.0))
        with self.assertRaises(ValueError):
            s.timeline(box, (3.0, 3.0))
        with self.assertRaises(ValueError):
            s.view(box, (0.0, 0.0), (0.0, 1.0))
        with self.assertRaises(ValueError):
            s.view(box, (0.0, 1.0), (-1.0, -1.0))
        # Inverted spans
        with self.assertRaises(ValueError):
            s.chart(box, (5.0, 1.0), (0.0, 1.0))
        with self.assertRaises(ValueError):
            s.chart(box, (0.0, 1.0), (10.0, 0.0))
        with self.assertRaises(ValueError):
            s.timeline(box, (4.0, 1.0))
        with self.assertRaises(ValueError):
            s.view(box, (2.0, -2.0), (0.0, 1.0))
        with self.assertRaises(ValueError):
            s.view(box, (0.0, 1.0), (5.0, 0.0))
        # Non-finite bounds (NaN / Inf)
        for bad in ((float("nan"), 1.0), (0.0, float("nan")), (float("-inf"), 1.0), (0.0, float("inf"))):
            with self.assertRaises(ValueError):
                s.chart(box, bad, (0.0, 1.0))
            with self.assertRaises(ValueError):
                s.timeline(box, bad)
            with self.assertRaises(ValueError):
                s.view(box, bad, (0.0, 1.0))

    def test_verify_png_handles_transparency(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-sketch-alpha-") as tmp:
            # 1. Transparent background with opaque black line -> PASS
            trans_lines = Path(tmp) / "trans_lines.png"
            im = Image.new("RGBA", (200, 150), (0, 0, 0, 0))
            for x in range(20, 180):
                for y in range(60, 90):
                    im.putpixel((x, y), (0, 0, 0, 255))
            im.save(trans_lines)
            ok, reason, _ = sketch.verify_png(trans_lines)
            self.assertTrue(ok, f"expected PASS on transparent bg with black lines, got: {reason}")

            # 2. Fully transparent PNG with varying hidden RGB -> FAIL (blank)
            hidden_rgb = Path(tmp) / "hidden_rgb.png"
            im2 = Image.new("RGBA", (200, 150), (0, 0, 0, 0))
            for x in range(0, 100):
                for y in range(0, 150):
                    im2.putpixel((x, y), (255, 0, 0, 0))
            for x in range(100, 200):
                for y in range(0, 150):
                    im2.putpixel((x, y), (0, 0, 255, 0))
            im2.save(hidden_rgb)
            ok2, reason2, _ = sketch.verify_png(hidden_rgb)
            self.assertFalse(ok2, "fully transparent PNG should fail as blank")
            self.assertIn("blank", reason2)

    def test_polygon_guards_fewer_than_three_points(self) -> None:
        s = sketch.Sketch(300, 200)
        v = s.view((20, 20, 280, 180), (0, 10), (0, 10))
        for bad in ([], [(10, 10)], [(10, 10), (20, 20)]):
            s.polygon(bad, fill="red", outline="ink")
            v.polygon([(0, 0)] * len(bad), fill="blue", outline="ink")

    def test_rgba_alpha_compositing(self) -> None:
        s = sketch.Sketch(200, 100, bg="white")
        s.rect((10, 10, 90, 90), fill=(200, 50, 40, 128))
        s.rect((110, 10, 190, 90), fill="#c8322880")
        px1 = s.img.getpixel((50, 50))
        px2 = s.img.getpixel((150, 50))
        self.assertEqual(px1, px2)
        # Blended between white (255,255,255) and (200,50,40) -> green channel ~152, not 50 and not 255
        self.assertGreater(px1[1], 100)
        self.assertLess(px1[1], 210)

    def test_view2d_band_y_middle_anchor_centered(self) -> None:
        s = sketch.Sketch(400, 200, bg="white")
        v = s.view((0, 0, 400, 200), (0.0, 10.0), (0.0, 10.0))
        v.band_y(2.0, 8.0, (230, 240, 250), label="CENTER", label_color="ink", anchor="mm")
        # Expect ink pixels near horizontal center x=200, none near right edge x=360..399
        mid_has_ink = any(
            s.img.getpixel((x, y)) == sketch.INK
            for x in range(170, 230)
            for y in range(80, 120)
        )
        right_has_ink = any(
            s.img.getpixel((x, y)) == sketch.INK
            for x in range(340, 398)
            for y in range(80, 120)
        )
        self.assertTrue(mid_has_ink, "expected band_y anchor='mm' label near horizontal center")
        self.assertFalse(right_has_ink, "band_y anchor='mm' label should not sit on right edge")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestSketch)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
    if result.wasSuccessful():
        print(f"SKETCH: PASS ({result.testsRun} tests)")
        sys.exit(0)
    print(f"SKETCH: FAIL ({len(result.failures)} failures, {len(result.errors)} errors)")
    sys.exit(1)
