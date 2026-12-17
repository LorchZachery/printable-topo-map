"""Marching squares on synthetic DEMs, contour interval choice, simplification, hillshade."""
import math
import unittest

import helpers  # noqa: F401
import contours as ct
import terrain


def grid(f, nx, ny):
    return [[f(j, i) for j in range(nx)] for i in range(ny)]


class MarchingSquares(unittest.TestCase):
    def test_plane_gives_straight_lines_at_exact_positions(self):
        rows = grid(lambda x, y: 10.0 * x, 11, 6)  # rises to the east, 10 per column
        res = ct.marching_squares(rows, [25.0, 55.0])
        self.assertEqual(set(res), {25.0, 55.0})
        for level, xpos in ((25.0, 2.5), (55.0, 5.5)):
            lines = res[level]
            self.assertEqual(len(lines), 1)
            pts = lines[0]
            self.assertEqual(len(pts), 6)  # one crossing per row
            for x, y in pts:
                self.assertAlmostEqual(x, xpos)
            ys = sorted(y for _, y in pts)
            self.assertEqual(ys, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])

    def test_cone_gives_closed_rings_of_right_radius(self):
        c = 20
        rows = grid(lambda x, y: 100 - math.hypot(x - c, y - c), 41, 41)
        res = ct.marching_squares(rows, [85.0, 90.0])
        for level, radius in ((85.0, 15.0), (90.0, 10.0)):
            self.assertEqual(len(res[level]), 1)
            ring = res[level][0]
            self.assertEqual(ring[0], ring[-1], "ring is closed")
            for x, y in ring:
                self.assertAlmostEqual(math.hypot(x - c, y - c), radius, delta=0.08)

    def test_level_on_grid_values_and_flat_areas(self):
        rows = [[0, 0, 0], [0, 10, 0], [0, 0, 0]]
        res = ct.marching_squares(rows, [10.0, 0.0, 5.0])
        self.assertNotIn(0.0, res)    # nothing strictly below 0: no crossing
        self.assertIn(10.0, res)      # level equal to the peak still produces a ring
        self.assertEqual(len(res[5.0]), 1)
        ring = res[5.0][0]
        self.assertEqual(ring[0], ring[-1])
        self.assertEqual(len(ring), 5)

    def test_saddle_cells_never_cross(self):
        # checkerboard of highs and lows: every interior cell is a saddle
        rows = grid(lambda x, y: 10.0 if (x + y) % 2 == 0 else 0.0, 6, 6)
        res = ct.marching_squares(rows, [5.0])
        # each edge crossing point appears in at most one polyline position (no shared vertices
        # except a ring's closing point) -> lines do not cross or branch
        seen = {}
        for line in res[5.0]:
            pts = line[:-1] if line[0] == line[-1] and len(line) > 2 else line
            for p in pts:
                seen[p] = seen.get(p, 0) + 1
        self.assertTrue(all(v == 1 for v in seen.values()))

    def test_many_levels_match_single_level_runs(self):
        rows = grid(lambda x, y: 50 * math.sin(x / 4.0) * math.cos(y / 5.0) + 2 * x, 30, 25)
        levels = [float(v) for v in range(-40, 101, 10)]
        together = ct.marching_squares(rows, levels)
        for lv in levels:
            alone = ct.marching_squares(rows, [lv]).get(lv, [])
            self.assertEqual(sorted(len(p) for p in together.get(lv, [])), sorted(len(p) for p in alone))

    def test_levels_helper(self):
        self.assertEqual(ct.levels(3, 100, 40), [40, 80])
        self.assertEqual(ct.levels(40, 120, 40), [80, 120])
        self.assertEqual(ct.levels(-25, 5, 10), [-20, -10, 0])


class Interval(unittest.TestCase):
    def test_base_intervals(self):
        # moderate terrain: 30% slopes, 400 m relief
        self.assertEqual(ct.choose_interval(24000, "ft", 400, 0.3), (40, 5))
        self.assertEqual(ct.choose_interval(25000, "m", 400, 0.3), (20, 5))
        self.assertEqual(ct.choose_interval(100000, "m", 1500, 0.3), (50, 5))
        self.assertEqual(ct.choose_interval(62500, "m", 800, 0.3), (25, 4))

    def test_steep_terrain_steps_up(self):
        iv, _ = ct.choose_interval(24000, "ft", 1500, 2.0)  # cliffs: 40 ft lines would merge
        self.assertGreater(iv, 40)
        spacing = iv * 0.3048 / 2.0 / 24000 * 1000
        self.assertGreaterEqual(spacing, ct.MIN_SPACING_MM)

    def test_flat_terrain_steps_down_at_most_two_rungs(self):
        self.assertEqual(ct.choose_interval(24000, "ft", 30, 0.02)[0], 10)
        self.assertEqual(ct.choose_interval(24000, "ft", 0.5, 0.001)[0], 10)
        self.assertEqual(ct.choose_interval(25000, "m", 60, 0.05)[0], 10)

    def test_nonstandard_scale_uses_nearest(self):
        self.assertEqual(ct.base_interval(31680, "ft"), 40)
        self.assertEqual(ct.base_interval(80000, "m"), 50)


class Simplify(unittest.TestCase):
    def test_douglas_peucker(self):
        pts = [(0, 0), (1, 0.01), (2, -0.01), (3, 0), (3, 5)]
        self.assertEqual(ct.simplify(pts, 0.1), [(0, 0), (3, 0), (3, 5)])
        self.assertEqual(ct.simplify(pts, 0.0), pts)
        self.assertEqual(ct.polyline_length([(0, 0), (3, 4)]), 5)


class Relief(unittest.TestCase):
    def test_flat_is_white_and_shadowed_slope_is_darker(self):
        flat = [[100.0] * 5 for _ in range(5)]
        img = terrain.hillshade(flat, 10)
        self.assertEqual(len(img), 5 * 5 * 3)
        self.assertEqual(set(img), {255})
        # slope facing south-east (away from a north-west light) gets darker
        se = [[-(x + y) * 5.0 for x in range(5)] for y in range(5)]
        nw = [[(x + y) * 5.0 for x in range(5)] for y in range(5)]
        self.assertLess(terrain.hillshade(se, 10)[36], 200)
        self.assertEqual(terrain.hillshade(nw, 10)[36], 255)

    def test_slope_stats_and_smooth(self):
        rows = grid(lambda x, y: 0.5 * x * 10, 20, 20)  # 0.5 rise/run at 10 m spacing
        lo, hi, p95 = terrain.slope_stats(rows, 10)
        self.assertAlmostEqual(p95, 0.5, places=6)
        self.assertEqual((lo, hi), (0.0, 95.0))
        sm = terrain.smooth(rows)
        self.assertAlmostEqual(sm[10][10], rows[10][10])  # a plane is unchanged inside


if __name__ == "__main__":
    unittest.main()
