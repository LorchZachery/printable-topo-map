"""End-to-end runs of topo_map.py with mocked downloads: full map, offline behavior, tiling."""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest

import helpers
import mvt
import topo_map

BIERSTADT = os.path.join(helpers.FIXTURES, "mount-bierstadt.gpx")


def osm_tile():
    return mvt.encode({
        "transportation": [(2, [[(0, 2048), (4096, 2100)]], {"class": "path", "subclass": "path"}),
                           (2, [[(2048, 0), (2000, 4096)]], {"class": "secondary"})],
        "transportation_name": [(2, [[(0, 2048), (4096, 2100)]], {"class": "path", "name": "Test Trail"})],
        "mountain_peak": [(1, [[(1000, 1000)]], {"name": "Synthetic Peak", "ele": 4100, "class": "peak"})],
        "landcover": [(3, [[(0, 0), (1500, 0), (1500, 1500), (0, 1500), (0, 0)]], {"class": "wood"})],
        "water": [(3, [[(3000, 3000), (3500, 3000), (3500, 3400), (3000, 3000)]], {"class": "lake"})],
        "water_name": [(1, [[(3300, 3200)]], {"class": "lake", "name": "Test Lake"})],
        "waterway": [(2, [[(0, 4000), (4096, 3900)]], {"class": "stream", "name": "Test Creek"})],
    })


def run(args, getter):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = topo_map.main(args, getter=getter)
    return code, out.getvalue(), err.getvalue()


def text_of(pdf_bytes):
    return b"".join(helpers.content_streams(pdf_bytes)).decode("latin-1")


class FullMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.getter = helpers.fake_getter(mvt_bytes=osm_tile())
        cls.pdf = os.path.join(cls.tmp, "map.pdf")
        cls.code, cls.out, cls.err = run([BIERSTADT, "--scale", "1:24000", "--paper", "letter", "-o", cls.pdf,
                                          "--cache-dir", os.path.join(cls.tmp, "cache"), "--json",
                                          "--date", "2026-07-01"], cls.getter)
        with open(cls.pdf, "rb") as f:
            cls.data = f.read()

    def test_exit_and_summary(self):
        self.assertEqual(self.code, 0, self.err)
        s = json.loads(self.out)
        self.assertEqual((s["scale"], s["paper"], s["pages"], s["units"]), ("1:24,000", "letter", 1, "ft"))
        self.assertEqual(s["utm_zone"], "13N")
        self.assertTrue(s["openstreetmap"])
        self.assertIn(s["contour_interval"], (20, 40, 80))
        self.assertAlmostEqual(s["route"]["distance_m"] / 1609.344, 7.1, delta=0.2)

    def test_pdf_is_valid_with_raster_and_vectors(self):
        objs = helpers.check_pdf(self.data)
        self.assertEqual(helpers.page_count(self.data), 1)
        self.assertTrue(any(b"/Subtype /Image" in b and b"/DeviceRGB" in b for b in objs.values()))
        self.assertIn(b"/MediaBox [0 0 792 612]", self.data)  # Letter landscape for this wide route

    def test_margin_furniture(self):
        t = text_of(self.data)
        for needle in ("Mount Bierstadt", "Scale 1:24,000", "Contour interval", "index contours",
                       "Not for navigation without a compass and current map",
                       "Made with printable-topo-map by Lorch Labs", "OpenStreetMap contributors",
                       "Terrain Tiles", "magcalc", "UTM zone 13N", "000mE", "000mN", "True north",
                       "2026-07-01", "kilometer", "mile", "Legend"):
            self.assertIn(needle, t)
        self.assertNotIn("declination is", t.replace("Magnetic declination is not printed", ""))

    def test_map_content(self):
        t = text_of(self.data)
        self.assertIn("Synthetic Peak", t)      # OSM peak label
        self.assertIn("Test Lake", t)
        self.assertIn(r"(Trailhead \(start/finish\)) Tj", t)  # out-and-back: one marker, named by the waypoint
        self.assertRegex(t, r"\(\d{4,5}\) Tj")  # contour elevation labels
        self.assertRegex(t, r"\(1, 6\) Tj")     # merged mile markers on the out-and-back
        self.assertIn("0.86 0 0.47 RG", t)      # track color

    def test_only_allowed_hosts_were_called(self):
        hosts = {re.match(r"https://([^/]+)/", u).group(1) for u in self.getter.calls}
        self.assertEqual(hosts, {"elevation-tiles-prod.s3.amazonaws.com", "tiles.openfreemap.org"})


class Offline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cache = os.path.join(self.tmp, "cache")

    def test_offline_exits_2_with_clear_message(self):
        pdf = os.path.join(self.tmp, "x.pdf")
        code, out, err = run([BIERSTADT, "-o", pdf, "--cache-dir", self.cache, "-q"],
                             helpers.fake_getter(osm=False, fail_terrain=True))
        self.assertEqual(code, 2)
        self.assertIn("elevation-tiles-prod.s3.amazonaws.com", err)
        self.assertIn("--no-elevation", err)
        self.assertFalse(os.path.exists(pdf))

    def test_offline_flag_with_empty_cache(self):
        getter = helpers.fake_getter()
        code, out, err = run([BIERSTADT, "-o", os.path.join(self.tmp, "x.pdf"), "--cache-dir", self.cache,
                              "--offline", "-q"], getter)
        self.assertEqual(code, 2)
        self.assertEqual(getter.calls, [])

    def test_no_elevation_no_osm_needs_no_network(self):
        getter = helpers.fake_getter(osm=False, fail_terrain=True)
        pdf = os.path.join(self.tmp, "plain.pdf")
        code, out, err = run([BIERSTADT, "--no-elevation", "--no-osm", "-o", pdf, "--cache-dir", self.cache,
                              "-q"], getter)
        self.assertEqual(code, 0, err)
        self.assertEqual(getter.calls, [])
        with open(pdf, "rb") as f:
            data = f.read()
        helpers.check_pdf(data)
        self.assertIn("No contours", text_of(data))

    def test_osm_outage_still_makes_map_with_note(self):
        pdf = os.path.join(self.tmp, "noosm.pdf")
        code, out, err = run([BIERSTADT, "--scale", "1:100000", "-o", pdf, "--cache-dir", self.cache, "--json",
                              "-q"], helpers.fake_getter(osm=False))
        self.assertEqual(code, 0, err)
        s = json.loads(out)
        self.assertFalse(s["openstreetmap"])
        self.assertTrue(any("OpenStreetMap" in n for n in s["notes"]))
        with open(pdf, "rb") as f:
            self.assertNotIn("OpenStreetMap contributors", text_of(f.read()))


class TilingAndModes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def write_long_route(self):
        p = os.path.join(self.tmp, "long.gpx")
        pts = "".join('<trkpt lat="%.5f" lon="%.5f"/>' % (39.62 - i * 0.001, -105.75 + i * 0.0015)
                      for i in range(101))
        with open(p, "w") as f:
            f.write('<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Long</name><trkseg>%s'
                    '</trkseg></trk></gpx>' % pts)
        return p

    def test_multi_page_with_index(self):
        pdf = os.path.join(self.tmp, "long.pdf")
        code, out, err = run([self.write_long_route(), "--scale", "1:24000", "--no-elevation", "--no-osm",
                              "-o", pdf, "--json", "-q"], helpers.fake_getter())
        self.assertEqual(code, 0, err)
        s = json.loads(out)
        self.assertGreater(s["sheets"], 1)
        self.assertEqual(s["pages"], s["sheets"] + 1)
        with open(pdf, "rb") as f:
            data = f.read()
        helpers.check_pdf(data)
        self.assertEqual(helpers.page_count(data), s["pages"])
        t = text_of(data)
        self.assertIn("index of sheets", t)
        self.assertIn("Sheet 2 of %d" % s["sheets"], t)
        self.assertIn("Adjacent:", t)

    def test_plan_mode_makes_no_requests(self):
        getter = helpers.fake_getter()
        code, out, err = run([self.write_long_route(), "--plan"], getter)
        self.assertEqual(json.loads(out)["scale"], "1:100,000")  # auto: one page at the smallest scale
        code, out, err = run([self.write_long_route(), "--plan", "--scale", "24k"], getter)
        self.assertEqual(code, 0, err)
        self.assertEqual(getter.calls, [])
        plan = json.loads(out)
        self.assertEqual(plan["scale"], "1:24,000")
        self.assertGreater(plan["sheets"], 1)
        self.assertEqual(len(plan["sheets_detail"]), plan["sheets"])

    def test_center_mode_metric_defaults_outside_us(self):
        code, out, err = run(["--center", "45.9763,7.6586", "--size-km", "3", "--plan"], helpers.fake_getter())
        self.assertEqual(code, 0, err)
        plan = json.loads(out)
        self.assertEqual((plan["units"], plan["paper"], plan["utm_zone"]), ("m", "a4", "32N"))
        self.assertEqual(plan["scale"], "1:25,000")

    def test_center_mode_full_render_small_area(self):
        pdf = os.path.join(self.tmp, "c.pdf")
        code, out, err = run(["--center", "39.5827,-105.6688", "--size-km", "2", "--scale", "1:100000",
                              "--no-osm", "--grid", "both", "-o", pdf, "--cache-dir",
                              os.path.join(self.tmp, "cache"), "--json", "-q"], helpers.fake_getter())
        self.assertEqual(code, 0, err)
        with open(pdf, "rb") as f:
            data = f.read()
        helpers.check_pdf(data)
        t = text_of(data)
        self.assertIn("Latitude/longitude", t)
        self.assertIn("1:100,000", t)

    def test_bad_arguments(self):
        g = helpers.fake_getter()
        self.assertEqual(run([BIERSTADT, "--center", "1,2"], g)[0], 1)
        self.assertEqual(run([], g)[0], 1)
        self.assertEqual(run([BIERSTADT, "--scale", "huge"], g)[0], 1)
        self.assertEqual(run(["--center", "95,0"], g)[0], 1)
        self.assertEqual(run(["--center", "88,0", "--plan"], g)[0], 1)
        code, out, err = run([os.path.join(self.tmp, "missing.gpx")], g)
        self.assertEqual(code, 1)
        self.assertIn("not found", err)
        self.assertEqual(g.calls, [])


if __name__ == "__main__":
    unittest.main()
