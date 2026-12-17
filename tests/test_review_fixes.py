"""Regression tests for the robustness review: job-size caps, outlier points, the antimeridian,
download and cache corruption, attribution, zone notes, labels, text folding, output handling."""
import contextlib
import io
import json
import os
import random
import re
import tempfile
import time
import unittest
from unittest import mock

import helpers
import geo
import layout as lay
import mvt
import net
import osm
import pdfgen
import routes
import terrain
import topo_map

BIERSTADT = os.path.join(helpers.FIXTURES, "mount-bierstadt.gpx")


def run(args, getter=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = topo_map.main(args, getter=getter or helpers.fake_getter(osm=False))
    return code, out.getvalue(), err.getvalue()


def text_of(path):
    with open(path, "rb") as f:
        return b"".join(helpers.content_streams(f.read())).decode("latin-1")


def write_gpx(path, pts, name="Test route", wpts=()):
    body = "".join('<trkpt lat="%.6f" lon="%.6f"/>\n' % p for p in pts)
    w = "".join('<wpt lat="%.6f" lon="%.6f"><name>%s</name></wpt>\n' % (a, b, n) for a, b, n in wpts)
    with open(path, "w") as f:
        f.write('<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
                "<metadata><name>%s</name></metadata>%s<trk><name>%s</name><trkseg>\n%s</trkseg></trk></gpx>"
                % (name, w, name, body))
    return path


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cache = os.path.join(self.tmp, "cache")

    def p(self, name):
        return os.path.join(self.tmp, name)


# 1. job size limits and outlier points
class JobSize(Tmp):
    def long_route(self, km=150):
        return write_gpx(self.p("long.gpx"), [(40.0 + i * 0.01, -105.5) for i in range(int(km / 1.11))])

    def test_plan_refuses_huge_explicit_scale_quickly(self):
        t = time.time()
        code, out, err = run([self.long_route(), "--scale", "1:24000", "--plan"])
        self.assertEqual(code, 1)
        self.assertIn("--scale", err)
        self.assertIn("split", err)
        self.assertLess(time.time() - t, 5)

    def test_size_km_200_does_not_explode(self):
        t = time.time()
        code, out, err = run(["--center", "40,-105", "--size-km", "200", "--scale", "1:24000", "--plan"])
        self.assertEqual(code, 1)
        self.assertIn("km", err)
        code, out, err = run(["--center", "40,-105", "--size-km", "200", "--plan"])
        self.assertEqual(code, 1)
        self.assertLess(time.time() - t, 5)

    def test_tile_area_checks_size_before_point_loop(self):
        pts = [(500000.0 + i, 4400000.0) for i in range(200000)]
        t = time.time()
        with self.assertRaises(lay.TooBig):
            lay.tile_area((0, 0, 2e6, 2e6), 5000, 4000, 100, points=pts)
        self.assertLess(time.time() - t, 1)

    def test_max_pages_is_respected_and_capped(self):
        code, out, err = run([self.long_route(60), "--plan", "--json", "--max-pages", "2"])
        if code == 0:
            self.assertLessEqual(json.loads(out)["sheets"], 2)
        else:
            self.assertIn("max-pages", err)
        code, out, err = run([BIERSTADT, "--plan", "--max-pages", "31"])
        self.assertEqual(code, 1)
        self.assertIn("between 1 and 30", err)
        with self.assertRaises(ValueError):
            lay.plan((0, 0, 1000, 1000), max_pages=31)

    def test_terrain_tile_cap_before_download(self):
        getter = helpers.fake_getter()
        dem = terrain.TerrariumDEM(net.CachedFetcher(self.cache, getter=getter), zoom=14)
        with self.assertRaises(lay.TooBig):
            dem.ensure([(x, y) for x in range(50) for y in range(40)])
        self.assertEqual(getter.calls, [])

    def test_null_island_point_is_dropped_in_plan(self):
        with open(BIERSTADT) as f:
            gpx = f.read()
        idx = [m.start() for m in re.finditer("<trkpt", gpx)][10]
        path = self.p("null.gpx")
        with open(path, "w") as f:
            f.write(gpx[:idx] + '<trkpt lat="0" lon="0"><ele>0</ele></trkpt>\n' + gpx[idx:])
        t = time.time()
        code, out, err = run([path, "--plan", "--json"])
        self.assertEqual(code, 0, err)
        s = json.loads(out)
        self.assertEqual((s["sheets"], s["scale"]), (1, "1:24,000"))
        self.assertTrue(any("0,0" in n for n in s["notes"]))
        self.assertLess(time.time() - t, 5)

    def test_spike_dropped_and_big_jump_refused(self):
        r = routes.Route("x", [{"name": "", "points": [(40, -105), (40.001, -105), (10, 10), (40.002, -105)]}])
        notes = routes.clean_route(r)
        self.assertEqual(len(r.lines[0]["points"]), 3)
        self.assertTrue(notes)
        r = routes.Route("x", [{"name": "", "points": [(40, -105), (40.001, -105), (45, -100), (45.001, -100)]}])
        with self.assertRaises(routes.RouteError):
            routes.clean_route(r)


# 2. antimeridian
class Antimeridian(Tmp):
    def test_fiji_route_across_180(self):
        pts = [(-16.80 + i * 0.0004, 179.97 + i * 0.002) for i in range(31)]
        pts = [(a, b - 360 if b > 180 else b) for a, b in pts]
        self.assertTrue(any(b < 0 for a, b in pts) and any(b > 0 for a, b in pts))
        path = write_gpx(self.p("fiji.gpx"), pts, "Fiji")
        getter = helpers.fake_getter(mvt_bytes=mvt.encode(
            {"transportation": [(2, [[(0, 2048), (4096, 2100)]], {"class": "path"})]}))
        out = self.p("fiji.pdf")
        code, so, err = run([path, "--scale", "1:24000", "-o", out, "--cache-dir", self.cache, "--json"], getter)
        self.assertEqual(code, 0, err)
        terr = [u for u in getter.calls if "terrarium" in u]
        self.assertLess(len(terr), 40)
        xs = {int(re.search(r"/14/(\d+)/", u).group(1)) for u in terr}
        self.assertTrue(all(0 <= x < 2 ** 14 for x in xs))
        self.assertTrue({0, 2 ** 14 - 1} <= xs)    # tiles on both sides of 180
        pbf = [u for u in getter.calls if u.endswith(".pbf")]
        self.assertTrue(0 < len(pbf) < 40)          # OSM not silently dropped
        self.assertTrue(json.loads(so)["openstreetmap"])

    def test_tile_range_and_unwrap(self):
        x0, y0, x1, y1 = osm.tile_range(-16.9, 179.9, -16.7, -179.9, 14)
        self.assertTrue(0 < x1 - x0 < 30)
        self.assertAlmostEqual(terrain.unwrap_lon(-179.9, 179.9), 180.1)
        self.assertAlmostEqual(terrain.unwrap_lon(179.9, -179.9), -180.1)


# 3. network errors
class FakeResp:
    def __init__(self, data, length=None):
        self.data, self.headers = data, {"Content-Length": str(length if length is not None else len(data))}

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class HttpGet(unittest.TestCase):
    def test_short_body_is_retried(self):
        seq = [FakeResp(b"abc", 10), FakeResp(b"0123456789")]
        with mock.patch.object(net.urllib.request, "urlopen", side_effect=lambda *a, **k: seq.pop(0)), \
                mock.patch.object(net.time, "sleep"):
            self.assertEqual(net.http_get("https://example.invalid/x"), b"0123456789")

    def test_incomplete_read_and_value_error_become_network_error(self):
        import http.client
        errs = [http.client.IncompleteRead(b"x", 5), ValueError("bad"), FakeResp(b"ab", 9)]

        def urlopen(*a, **k):
            e = errs.pop(0)
            if isinstance(e, Exception):
                raise e
            return e
        with mock.patch.object(net.urllib.request, "urlopen", side_effect=urlopen), \
                mock.patch.object(net.time, "sleep"):
            with self.assertRaises(net.NetworkError):
                net.http_get("https://example.invalid/x")


# 4. malformed vector tiles
class VectorTiles(Tmp):
    def test_wrong_wire_type_and_garbage(self):
        with self.assertRaises(mvt.MVTError):
            mvt.decode(b"\x18\x01")             # layer field sent as a varint
        good = mvt.encode({"water": [(3, [[(0, 0), (10, 0), (10, 10), (0, 0)]], {"class": "lake"})]})
        rnd = random.Random(7)
        for i in range(400):
            data = bytearray(good)
            for _ in range(rnd.randint(1, 4)):
                data[rnd.randrange(len(data))] = rnd.randrange(256)
            try:
                mvt.decode(bytes(data))
            except mvt.MVTError:
                pass                                # anything else is a bug

    def test_corrupt_osm_tile_map_still_made(self):
        getter = helpers.fake_getter(mvt_bytes=b"\x18\x01garbage")
        out = self.p("m.pdf")
        code, so, err = run([BIERSTADT, "-o", out, "--cache-dir", self.cache, "--json"], getter)
        self.assertEqual(code, 0, err)
        s = json.loads(so)
        self.assertFalse(s["openstreetmap"])
        self.assertTrue(any("OpenStreetMap features not included" in n for n in s["notes"]))
        left = [f for r, _, fs in os.walk(self.cache) for f in fs if f.endswith(".pbf")]
        self.assertEqual(left, [])


# 5. corrupt cached elevation tiles
class CorruptCache(Tmp):
    def args(self):
        return [BIERSTADT, "--no-osm", "-o", self.p("m.pdf"), "--cache-dir", self.cache]

    def pngs(self):
        return [os.path.join(r, f) for r, _, fs in os.walk(self.cache) for f in fs if f.endswith(".png")]

    def test_corrupt_cached_png_is_downloaded_again(self):
        self.assertEqual(run(self.args(), helpers.fake_getter(osm=False))[0], 0)
        for p in self.pngs():
            with open(p, "wb") as f:
                f.write(b"\x89PNG truncated")
        code, out, err = run(self.args(), helpers.fake_getter(osm=False))
        self.assertEqual(code, 0, err)
        for p in self.pngs():
            with open(p, "rb") as f:
                self.assertGreater(len(f.read()), 1000)

    def test_persistent_corruption_has_its_own_message(self):
        base = helpers.fake_getter(osm=False)

        def getter(url):
            data = base(url)
            return data[:60] if "terrarium" in url else data
        code, out, err = run(self.args(), getter)
        self.assertEqual(code, 2)
        self.assertIn("corrupt data", err)
        self.assertIn(os.path.join(self.cache, "terrarium"), err)
        self.assertNotIn("internet", err)


# 6. elevation attribution
class Attribution(Tmp):
    def test_region_notices(self):
        import attribution
        co = attribution.notices((39.5, -105.8, 39.7, -105.6))
        self.assertTrue(any("U.S. Geological Survey" in n for n in co))
        self.assertTrue(any("ETOPO1" in n for n in co))
        self.assertFalse(any("New Zealand" in n for n in co))
        nz = attribution.notices((-44.8, 168.5, -44.6, 168.8))
        self.assertTrue(any("Land Information New Zealand" in n for n in nz))
        fiji = attribution.notices((-16.9, 179.9, -16.7, 180.1))
        self.assertEqual(len(fiji), 2)                 # only the global notices

    def test_map_prints_usgs_notice(self):
        out = self.p("m.pdf")
        self.assertEqual(run([BIERSTADT, "--no-osm", "-o", out, "--cache-dir", self.cache])[0], 0)
        t = text_of(out)
        self.assertIn("courtesy of the", t)
        self.assertIn("Geological Survey", t)
        self.assertNotIn("Kartverket", t)
        self.assertNotIn(".;", t)


# 7. UTM zone note
class ZoneNote(Tmp):
    def test_sheet_crossing_zone_boundary(self):
        path = write_gpx(self.p("z.gpx"), [(48.6 + i * 0.0005, -114.08 + i * 0.002667) for i in range(61)])
        out = self.p("z.pdf")
        code, so, err = run([path, "--no-osm", "--no-elevation", "-o", out, "--cache-dir", self.cache])
        self.assertEqual(code, 0, err)
        t = text_of(out)
        self.assertIn("shows UTM zone 11", t)
        self.assertIn("set it to zone 12N", t)

    def test_no_note_inside_one_zone(self):
        out = self.p("b.pdf")
        run([BIERSTADT, "--no-osm", "--no-elevation", "-o", out, "--cache-dir", self.cache])
        self.assertNotIn("a GPS on automatic zone", text_of(out))


# 8. summit triangles always drawn; 15. tick numbers never dropped; 14. index clip
TRI = re.compile(r"0\.15 0\.1 0\.05 rg\n[-\d. ]+ m [-\d. ]+ l [-\d. ]+ l h\nf")


class Labels(Tmp):
    def test_summit_triangle_without_label(self):
        peaks = [(1, [[(1500 + 12 * i, 1500 + 9 * (i % 3))]],
                  {"name": "Very Long Crowded Summit Name %d" % i, "ele": 4000 + i, "class": "peak"})
                 for i in range(12)]
        getter = helpers.fake_getter(mvt_bytes=mvt.encode({"mountain_peak": peaks}))
        out = self.p("p.pdf")
        code, so, err = run([BIERSTADT, "--no-elevation", "-o", out, "--cache-dir", self.cache], getter)
        self.assertEqual(code, 0, err)
        t = text_of(out)
        triangles = len(TRI.findall(t))
        labels = len(re.findall(r"\(Very Long Crowded Summit Name \d+\) Tj", t)) // 2  # halo + fill
        self.assertGreaterEqual(triangles, 12)
        self.assertGreater(triangles, labels)

    def test_tick_numbers_are_never_dropped(self):
        pts = []
        for leg in range(30):  # dense zigzag: no free space near most ticks
            lat = 40.0 + leg * 0.00018
            lons = [-105.5 + j * 0.0012 for j in range(10)]
            pts += [(lat, lon) for lon in (lons if leg % 2 == 0 else lons[::-1])]
        path = write_gpx(self.p("zz.gpx"), pts, "Zigzag")
        out = self.p("zz.pdf")
        code, so, err = run([path, "--no-osm", "--no-elevation", "--scale", "1:24000", "--units", "m",
                             "-o", out, "--cache-dir", self.cache, "--json"])
        self.assertEqual(code, 0, err)
        s = json.loads(so)
        self.assertGreater(s["forced_tick_labels"], 0)
        km = int(s["route"]["distance_m"] // 1000)
        seen = set()
        for txt in re.findall(r"/F2 6 Tf 1 0 0 1 [-\d.]+ [-\d.]+ Tm \(([\d, .]+)\) Tj", text_of(out)):
            seen |= {round(float(v)) for v in txt.split(",")}
        self.assertTrue(set(range(1, km + 1)) <= seen, (km, sorted(seen)))

    def test_index_page_clips_roads(self):
        road = {"transportation": [(2, [[(-40000, 2048), (40000, 2100)]], {"class": "primary"})]}
        getter = helpers.fake_getter(mvt_bytes=mvt.encode(road))
        path = write_gpx(self.p("l.gpx"), [(39.5 + i * 0.002, -105.7) for i in range(60)])
        out = self.p("l.pdf")
        code, so, err = run([path, "--no-elevation", "--scale", "1:24000", "--paper", "letter",
                             "--orientation", "landscape", "-o", out, "--cache-dir", self.cache, "--json"],
                            getter)
        self.assertEqual(code, 0, err)
        self.assertGreater(json.loads(so)["pages"], 1)
        with open(out, "rb") as f:
            streams = [s.decode("latin-1") for s in helpers.content_streams(f.read())]
        idx = [s for s in streams if "index of sheets" in s][0]
        clip = idx.index("re\nW n")
        self.assertLess(clip, idx.index("0.3 0.3 0.3 RG"))
        self.assertLess(idx.index("0.3 0.3 0.3 RG"), idx.index("Q", clip))


# 9. text folding
class TextFolding(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(pdfgen.encode_text("W\u0101naka"), b"Wanaka")
        self.assertEqual(pdfgen.encode_text("\u0141\u00f3d\u017a"), b"L\xf3dz")
        self.assertEqual(pdfgen.encode_text("\u0111 \u0131 \u0127 \u0153"), b"d i h \x9c")
        self.assertEqual(pdfgen.fold_text("\u0110akovo \u0130zmir"), "Dakovo Izmir")
        self.assertEqual(pdfgen.encode_text("\u00f8 \u00df \u00e6"), b"\xf8 \xdf \xe6")  # native WinAnsi glyphs
        self.assertEqual(pdfgen.encode_text("\u5bcc\u58eb"), b"??")


# 10. US detection
class InUS(unittest.TestCase):
    def test_cities(self):
        no = {"Vancouver": (49.28, -123.12), "Toronto": (43.65, -79.38), "Montreal": (45.50, -73.57),
              "Whitehorse": (60.72, -135.06), "Tijuana": (32.51, -117.04), "Monterrey": (25.69, -100.32),
              "Calgary": (51.05, -114.07), "Ciudad Juarez": (31.69, -106.42)}
        yes = {"Seattle": (47.61, -122.33), "Detroit": (42.33, -83.05), "San Diego": (32.72, -117.16),
               "El Paso": (31.76, -106.49), "Anchorage": (61.22, -149.90), "Juneau": (58.30, -134.42),
               "Adak": (51.88, -176.66), "Attu": (52.93, 173.2), "Honolulu": (21.31, -157.86),
               "Key West": (24.56, -81.78), "Mount Katahdin": (45.90, -68.92), "Bierstadt": (39.58, -105.67)}
        for name, (lat, lon) in no.items():
            self.assertFalse(topo_map.in_us(lat, lon), name)
        for name, (lat, lon) in yes.items():
            self.assertTrue(topo_map.in_us(lat, lon), name)


# 11. output path
class OutputPath(Tmp):
    def test_bad_output_fails_before_downloading(self):
        getter = helpers.fake_getter(osm=False)
        code, out, err = run([BIERSTADT, "-o", self.p("missing/dir/m.pdf"), "--cache-dir", self.cache], getter)
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)
        self.assertEqual(getter.calls, [])
        code, out, err = run([BIERSTADT, "-o", self.tmp, "--cache-dir", self.cache], getter)
        self.assertEqual(code, 1)
        self.assertIn("folder", err)

    def test_replace_is_reported_and_atomic(self):
        out = self.p("m.pdf")
        args = [BIERSTADT, "--no-osm", "--no-elevation", "-o", out, "--cache-dir", self.cache]
        code, so, err = run(args)
        self.assertNotIn("replaced", so)
        code, so, err = run(args)
        self.assertEqual(code, 0, err)
        self.assertIn("replaced the existing file", so)
        mode = os.stat(out).st_mode & 0o777
        umask = os.umask(0)
        os.umask(umask)
        self.assertEqual(mode, 0o666 & ~umask)          # not the 0600 of a temp file
        self.assertEqual(sorted(os.listdir(self.tmp)), ["cache", "m.pdf"] if os.path.isdir(self.cache)
                         else ["m.pdf"])


# 12, 13. OSM classification and water-name spacing
class OsmFeatures(Tmp):
    def test_transportation_name_skips_rail_and_ferry(self):
        line = [[(0, 2048), (4096, 2048)]]
        layers = mvt.decode(mvt.encode({"transportation_name": [
            (2, line, {"class": "rail", "name": "Railway"}), (2, line, {"class": "ferry", "name": "Ferry"}),
            (2, line, {"class": "aerialway", "name": "Gondola"}), (2, line, {"class": "path", "name": "Trail"})]}))
        f = osm.add_tile(osm.Features(), layers, 3000, 6000, 14, lambda lat, lon: (lon, lat))
        self.assertEqual([n for n, c, p in f.road_names], ["Trail"])

    def test_water_name_once_per_spacing(self):
        tile = mvt.encode({"water_name": [(1, [[(2048, 2048)]], {"class": "lake", "name": "Lake McDonald"})]})
        fetcher = net.CachedFetcher(self.cache, getter=helpers.fake_getter(mvt_bytes=tile))

        def project(lat, lon):
            return geo.to_utm(lat, lon, 12, False)[:2]
        bbox = (48.55, -114.05, 48.56, -113.85)      # a 15 km long lake, one tile row (like Lake McDonald)
        many = osm.fetch_features(fetcher, bbox, 13, project, name_spacing_m=50)
        few = osm.fetch_features(fetcher, bbox, 13, project, name_spacing_m=max(3000.0, 62500 * 0.15))
        self.assertGreater(len(many.water_names), 2)
        self.assertLessEqual(len(few.water_names), 2)


# 16. XML entities
class XmlEntities(Tmp):
    def test_doctype_entity_refused(self):
        path = self.p("x.gpx")
        with open(path, "w") as f:
            f.write('<?xml version="1.0"?>\n<!DOCTYPE gpx [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">]>\n'
                    '<gpx><wpt lat="39.5" lon="-105.6"><name>&b;</name></wpt></gpx>')
        with self.assertRaises(routes.RouteError) as cm:
            routes.load_route(path)
        self.assertIn("ENTITY", str(cm.exception))
        code, out, err = run([path, "--plan"])
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


# 17. cache management
class Cache(Tmp):
    def test_clear_cache(self):
        os.makedirs(os.path.join(self.cache, "terrarium", "14"))
        with open(os.path.join(self.cache, "terrarium", "14", "t.png"), "wb") as f:
            f.write(b"x" * 2000)
        with open(os.path.join(self.cache, "mine.txt"), "w") as f:
            f.write("not ours")
        code, out, err = run(["--clear-cache", "--cache-dir", self.cache])
        self.assertEqual(code, 0, err)
        self.assertIn(self.cache, out)
        self.assertIn("1 file", out)
        self.assertFalse(os.path.exists(os.path.join(self.cache, "terrarium")))
        self.assertTrue(os.path.exists(os.path.join(self.cache, "mine.txt")))

    def test_help_names_cache_location(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            topo_map.main(["--help"])
        self.assertIn("--clear-cache", out.getvalue())
        self.assertIn("cached in", out.getvalue())


if __name__ == "__main__":
    unittest.main()
