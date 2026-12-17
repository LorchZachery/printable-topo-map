"""Measured accuracy: parse the generated PDF (mocked tiles) and check, in points, that the UTM grid,
the scale bars and the track sit where the stated scale and the UTM projection put them."""
import contextlib
import io
import os
import re
import tempfile
import unittest

import helpers  # noqa: F401  (sets the import path)
import geo
import layout as lay
import routes
import topo_map

BIERSTADT = os.path.join(helpers.FIXTURES, "mount-bierstadt.gpx")
SCALE = 24000
K = lay.PT_PER_M / SCALE          # points per ground meter
TOL = 0.02                        # PDF numbers are written with 2 decimals
NUM = r"-?\d+(?:\.\d+)?"


def strokes(content):
    """[(stroke_rgb, width, [(x, y), ...])] for every stroked path outside text blocks."""
    color, width, path, out = None, None, None, []
    for line in content.split("\n"):
        if line.startswith("q ") or line.startswith("BT"):
            continue
        m = re.fullmatch(r"(%s) (%s) (%s) RG" % (NUM, NUM, NUM), line)
        if m:
            color = tuple(float(v) for v in m.groups())
            continue
        m = re.fullmatch(r"(%s) w" % NUM, line)
        if m:
            width = float(m.group(1))
            continue
        if re.fullmatch(r"(%s %s [ml] ?)+h?" % (NUM, NUM), line.strip()):
            path = [(float(a), float(b)) for a, b in re.findall(r"(%s) (%s) [ml]" % (NUM, NUM), line)]
            continue
        if line == "S" and path:
            out.append((color, width, path))
            path = None
    return out


class MeasuredAccuracy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        pdf = os.path.join(tmp, "m.pdf")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = topo_map.main([BIERSTADT, "--scale", "1:24000", "--paper", "letter", "--no-osm",
                                  "--units", "ft", "-o", pdf, "--cache-dir", os.path.join(tmp, "c")],
                                 getter=helpers.fake_getter(osm=False))
        assert code == 0, err.getvalue()
        with open(pdf, "rb") as f:
            cls.content = helpers.content_streams(f.read())[0].decode("latin-1")
        cls.paths = strokes(cls.content)

    def grid_lines(self):
        g = [p for c, w, p in self.paths if c == (0.1, 0.1, 0.1) and w == 0.3 and len(p) == 2
             and abs(p[0][0] - p[1][0]) + abs(p[0][1] - p[1][1]) > 100]   # not the legend sample
        xs = sorted(p[0][0] for p in g if abs(p[0][0] - p[1][0]) < 1e-6)
        ys = sorted(p[0][1] for p in g if abs(p[0][1] - p[1][1]) < 1e-6)
        return xs, ys

    def test_grid_square_is_one_km_at_scale(self):
        xs, ys = self.grid_lines()
        self.assertGreaterEqual(len(xs), 4)
        self.assertGreaterEqual(len(ys), 3)
        for a, b in list(zip(xs, xs[1:])) + list(zip(ys, ys[1:])):
            self.assertAlmostEqual(b - a, 1000 * K, delta=TOL)   # 118.11 pt = 41.67 mm

    def test_scale_bars(self):
        bars = {}
        for x, y, w in re.findall(r"(%s) (%s) (%s) 3.2 re\nB" % (NUM, NUM, NUM), self.content):
            bars.setdefault(float(y), []).append((float(x), float(w)))
        found = 0
        for y, segs in bars.items():
            x0 = min(s[0] for s in segs)
            total_w = max(s[0] + s[1] for s in segs) - x0
            m = None
            for cand in re.finditer(r"1 0 0 1 (%s) (%s) Tm \(([\d.]+) (mile|kilometer)s?\) Tj" % (NUM, NUM),
                                    self.content):
                if abs(float(cand.group(1)) - (x0 + total_w)) <= TOL and abs(float(cand.group(2)) - y - 5) < 0.05:
                    m = cand
            if not m or abs(float(m.group(1)) - (x0 + total_w)) > TOL:
                continue
            unit = 1609.344 if m.group(4) == "mile" else 1000.0
            self.assertAlmostEqual(total_w, float(m.group(3)) * unit * K, delta=TOL * 2)
            found += 1
        self.assertEqual(found, 2)   # a mile bar and a kilometer bar

    def test_track_vertices_at_projected_positions(self):
        r = routes.load_route(BIERSTADT)
        pts = r.lines[0]["points"]
        utm = [geo.to_utm(lat, lon, 13, False)[:2] for lat, lon in pts]
        track = max((p for c, w, p in self.paths if c == (0.86, 0.0, 0.47) and w == 1.7), key=len)
        self.assertEqual(len(track), len(utm))
        (x0, y0), (e0, n0) = track[0], utm[0]
        for (x, y), (e, n) in zip(track, utm):   # relative geometry: true scale, no rotation or skew
            self.assertAlmostEqual(x - x0, (e - e0) * K, delta=TOL)
            self.assertAlmostEqual(y - y0, (n - n0) * K, delta=TOL)
        xs, ys = self.grid_lines()               # absolute position against the 1000 m grid lines

        def off(v, grid_v, coord):
            d = ((v - grid_v) / K - coord % 1000.0) % 1000.0
            return min(d, 1000.0 - d)
        self.assertLess(off(x0, xs[0], e0), 1.0)   # within 1 m on the ground (0.12 pt)
        self.assertLess(off(y0, ys[0], n0), 1.0)


if __name__ == "__main__":
    unittest.main()
