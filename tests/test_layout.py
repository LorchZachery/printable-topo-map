"""Scale, paper and orientation fitting, and multi-page tiling."""
import unittest

import helpers  # noqa: F401
import layout as lay


class PaperMath(unittest.TestCase):
    def test_ground_size_of_paper(self):
        # 1 inch at 1:24,000 is 2,000 ft = 609.6 m
        self.assertAlmostEqual(lay.ground_m(72, 24000), 609.6, places=6)
        x0, y0, w, h = lay.frame_box("letter", "portrait")
        self.assertAlmostEqual(x0 * 2 + w, 612)
        self.assertGreater(y0, lay.PANEL_HEIGHT)
        gw, gh = lay.frame_ground("letter", "portrait", 24000)
        self.assertAlmostEqual(gw, w / 72 * 0.0254 * 24000)
        lw, lh = lay.frame_ground("letter", "landscape", 24000)
        self.assertGreater(lw, gw)
        self.assertLess(lh, gh)
        aw, ah = lay.frame_ground("a4", "portrait", 25000)
        self.assertAlmostEqual(lay.PAPER["a4"][0] / 72 * 25.4, 210.0, places=2)
        self.assertGreater(ah, aw)

    def test_parse_scale(self):
        for t in ("24000", "1:24000", "1:24,000", "24k", " 1 : 24 000 "):
            self.assertEqual(lay.parse_scale(t), 24000)
        self.assertEqual(lay.parse_scale("62.5k"), 62500)
        for bad in ("abc", "1:10", "1:5000000"):
            with self.assertRaises(ValueError):
                lay.parse_scale(bad)


class Fitting(unittest.TestCase):
    def test_wide_route_goes_landscape_tall_goes_portrait(self):
        self.assertEqual(lay.choose_orientation(5000, 2000, "letter", 24000), "landscape")
        self.assertEqual(lay.choose_orientation(2000, 4500, "letter", 24000), "portrait")
        self.assertIsNone(lay.choose_orientation(20000, 20000, "letter", 24000))

    def test_auto_scale_picks_most_detailed_single_page(self):
        small = lay.plan((0, 0, 3000, 1500), "ft", "letter")
        self.assertEqual((small.scale, len(small.sheets)), (24000, 1))
        self.assertTrue(small.auto_scale)
        medium = lay.plan((0, 0, 9000, 6000), "ft", "letter")
        self.assertEqual((medium.scale, len(medium.sheets)), (62500, 1))
        metric = lay.plan((0, 0, 8000, 5000), "m", "a4")
        self.assertEqual(metric.scale, 50000)
        line = [(x, 1500) for x in range(0, 60001, 100)]  # 60 km long, 3 km wide
        big = lay.plan((0, 0, 60000, 3000), "ft", "letter", points=line)
        self.assertEqual(big.scale, 62500)  # 1:24k would need more than max_pages (8) sheets
        self.assertGreater(len(big.sheets), 1)
        self.assertLessEqual(len(big.sheets), 8)
        many = lay.plan((0, 0, 60000, 3000), "ft", "letter", points=line, max_pages=20)
        self.assertEqual(many.scale, 24000)
        self.assertGreater(len(many.sheets), 8)

    def test_route_is_centered_and_padded(self):
        p = lay.plan((1000, 2000, 3000, 3000), "ft", "letter", scale=24000)
        s = p.sheets[0]
        self.assertAlmostEqual((s.e0 + s.e1) / 2, 2000)
        self.assertAlmostEqual((s.n0 + s.n1) / 2, 2500)
        self.assertLess(s.e0, 1000 - 200)  # 10 mm padding at 1:24k is 240 m

    def test_forced_orientation(self):
        p = lay.plan((0, 0, 3000, 1500), "ft", "letter", scale=24000, orientation="portrait")
        self.assertEqual(p.orientation, "portrait")
        self.assertEqual(len(p.sheets), 1)


class Tiling(unittest.TestCase):
    def test_tiles_cover_every_route_point_with_overlap(self):
        pts = [(x * 10.0, x * 5.0) for x in range(0, 2001)]  # 20 km x 10 km diagonal
        bbox = (0, 0, 20000, 10000)
        gw, gh = lay.frame_ground("letter", "portrait", 24000)
        ov = 0.012 * 24000
        sheets = lay.tile_area(bbox, gw, gh, ov, pts)
        for e, n in pts:
            self.assertTrue(any(s.contains(e, n) for s in sheets), (e, n))
        # neighbors overlap by exactly `ov`
        by_pos = {(s.row, s.col): s for s in sheets}
        for (r, c), s in by_pos.items():
            if (r, c + 1) in by_pos:
                self.assertAlmostEqual(s.e1 - by_pos[(r, c + 1)].e0, ov)
                self.assertEqual(s.neighbors["east"], by_pos[(r, c + 1)].number)
            if (r + 1, c) in by_pos:
                self.assertAlmostEqual(s.n0 - by_pos[(r + 1, c)].n1, -ov)
        # diagonal: corner tiles without route are dropped
        nx = max(s.col for s in sheets) + 1
        ny = max(s.row for s in sheets) + 1
        self.assertLess(len(sheets), nx * ny)
        # numbered in route order: sheet 1 holds the first point
        self.assertTrue(sheets[0].contains(*pts[0]))
        self.assertEqual([s.number for s in sheets], list(range(1, len(sheets) + 1)))

    def test_area_mode_keeps_all_tiles(self):
        gw, gh = 4000.0, 5000.0
        sheets = lay.tile_area((0, 0, 10000, 10000), gw, gh, 300)
        self.assertEqual(len(sheets), 3 * 3)
        self.assertAlmostEqual(min(s.e0 for s in sheets) + max(s.e1 for s in sheets), 10000)

    def test_single_tile_when_it_fits(self):
        sheets = lay.tile_area((0, 0, 1000, 1000), 4000, 5000, 300)
        self.assertEqual(len(sheets), 1)
        self.assertEqual(sheets[0].neighbors, {})

    def test_overlap_too_big(self):
        with self.assertRaises(ValueError):
            lay.tile_area((0, 0, 10000, 10000), 1000, 1000, 600)

    def test_nice_step(self):
        self.assertEqual(lay.nice_step(1300), 2000)
        self.assertEqual(lay.nice_step(5000), 5000)
        self.assertEqual(lay.nice_step(0.3), 0.5)


if __name__ == "__main__":
    unittest.main()
