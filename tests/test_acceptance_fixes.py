"""Regression tests for the acceptance-test defects: bathymetry and void masking, routes across
180 degrees, panel layout, OpenStreetMap per sheet, sheets along the route, auto scale for an area,
label collisions, off-sheet markers, waterways, too-many-pages advice and titles. No network."""
import contextlib
import io
import json
import math
import os
import re
import tempfile
import unittest
from unittest import mock

import helpers
import geo
import layout as lay
import mvt
import net
import osm
import pdfgen
import render
import routes
import terrain
import topo_map
from pdfgen import text_width


def run(args, getter=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = topo_map.main(args, getter=getter or helpers.fake_getter(osm=False))
    return code, out.getvalue(), err.getvalue()


def write_gpx(path, pts, name="Test route", wpts=()):
    body = "".join('<trkpt lat="%.6f" lon="%.6f"/>\n' % p for p in pts)
    w = "".join('<wpt lat="%.6f" lon="%.6f"><name>%s</name></wpt>\n' % (a, b, n) for a, b, n in wpts)
    with open(path, "w") as f:
        f.write('<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">'
                "<metadata><name>%s</name></metadata>%s<trk><name>%s</name><trkseg>\n%s</trkseg></trk></gpx>"
                % (name, w, name, body))
    return path


def grid(nx, ny, f):
    return [[float(f(i, j)) for j in range(nx)] for i in range(ny)]


class TextRecorder:
    """Patch pdfgen.Canvas.text to record every string drawn: (canvas id, x, y, s, size, font, align, angle)."""

    def __init__(self):
        self.items = []
        self._orig = pdfgen.Canvas.text
        rec = self

        def text(c, x, y, s, size, font=pdfgen.REGULAR, angle=0.0, align="left", **kw):
            rec.items.append((id(c), x, y, s, size, font, align, angle))
            return rec._orig(c, x, y, s, size, font=font, angle=angle, align=align, **kw)
        self.patch = mock.patch.object(pdfgen.Canvas, "text", text)

    def __enter__(self):
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()

    @staticmethod
    def box(item):
        _, x, y, s, size, font, align, angle = item
        w = text_width(s, size, font)
        x0 = {"left": x, "center": x - w / 2, "right": x - w}[align]
        return (x0, y - 0.21 * size, x0 + w, y + 0.72 * size)


def overlaps(a, b, tol=0.2):
    return a[0] < b[2] - tol and b[0] < a[2] - tol and a[1] < b[3] - tol and b[1] < a[3] - tol


# 1. bathymetry, voids, land below sea level
class SeaAndVoids(unittest.TestCase):
    def test_sea_floor_is_set_to_sea_level(self):
        # land rising east from the coast, sea floor falling west to -400 m
        rows = grid(60, 40, lambda i, j: (j - 20) * 10.0 if j >= 20 else (j - 20) * 20.0)
        out, st = terrain.clean_elevations(rows, 10.0)
        self.assertEqual(min(min(r) for r in out), 0.0)
        self.assertEqual(max(max(r) for r in out), max(max(r) for r in rows))
        self.assertEqual(st["sea"], 40 * 20)
        self.assertEqual(st["void"], 0)

    def test_negative_void_inside_land_is_filled_not_flattened(self):
        rows = grid(50, 50, lambda i, j: 400 + 2 * i + j)
        for i in range(20, 26):
            for j in range(10, 30):
                rows[i][j] = -9000.0
        out, st = terrain.clean_elevations(rows, 10.0)
        self.assertEqual(st["sea"], 0)
        self.assertEqual(st["void"], 6 * 20)
        lo = min(out[i][j] for i in range(20, 26) for j in range(10, 30))
        self.assertGreater(lo, 400)                       # filled from the rim, not set to 0
        self.assertLess(abs(out[23][20] - (400 + 46 + 20)), 15)

    def test_single_pit_and_raised_block_are_repaired(self):
        rows = grid(80, 80, lambda i, j: 800 + 3 * math.sin(i / 5.0) + j)
        rows[40][40] = 0.0                                # one-cell void well above sea level
        for i in range(10, 20):                           # a 230 m block standing in the terrain
            for j in range(50, 70):
                rows[i][j] += 230.0
        out, st = terrain.clean_elevations(rows, 5.5)
        self.assertGreater(out[40][40], 800)
        self.assertLess(max(out[i][j] - (800 + 3 * math.sin(i / 5.0) + j)
                            for i in range(10, 20) for j in range(50, 70)), 15)
        self.assertGreaterEqual(st["void"], 1 + 10 * 20)

    def test_real_steep_terrain_is_untouched(self):
        rows = grid(60, 60, lambda i, j: 2000 + 18.0 * j + 40 * math.sin(i / 3.0))  # 1:0.3 rock walls
        out, st = terrain.clean_elevations(rows, 9.0)
        self.assertEqual(st, {"sea": 0, "void": 0})
        self.assertEqual(out, rows)

    def test_death_valley_and_dead_sea_keep_land_below_sea_level(self):
        floor, names = terrain.depression_floor((36.2, -116.9, 36.3, -116.7))    # Badwater
        self.assertEqual((floor, names), (-90.0, ["Death Valley"]))
        self.assertEqual(terrain.depression_floor((31.4, 35.3, 31.6, 35.5))[0], -440.0)
        self.assertEqual(terrain.depression_floor((56.6, -5.2, 56.8, -4.9))[0], 0.0)  # Scotland
        basin = grid(40, 40, lambda i, j: -85 + 2.5 * math.hypot(i - 20, j - 20))       # -85 m floor
        kept, st = terrain.clean_elevations(basin, 30.0, floor=-90.0)
        self.assertAlmostEqual(min(min(r) for r in kept), -85.0)
        self.assertEqual(st["sea"], 0)
        flattened, st0 = terrain.clean_elevations(basin, 30.0, floor=0.0)  # the same values elsewhere: sea
        self.assertEqual(min(min(r) for r in flattened), 0.0)
        self.assertGreater(st0["sea"], 0)

    def test_mapped_sea_and_lakes_are_flattened_but_rivers_are_not(self):
        def f(e, n):  # sea surface at 33 m with a 500 m artifact cone, land rising east of 442 km
            if e < 442000:
                return 33.0 + max(0.0, 500.0 - math.hypot(e - 441000, n - 4381000))
            return 33.0 + (e - 442000) * 0.3
        route = routes.Route("Coast", [{"name": "t", "track": 1,
                                         "points": [geo.from_utm(442300, 4380500, 13), geo.from_utm(443500, 4381500, 13)]}])
        sea = [[(439000, 4378000), (442000, 4378000), (442000, 4384000), (439000, 4384000)]]
        river = [[(442500, 4378000), (442600, 4378000), (442600, 4384000), (442500, 4384000)]]

        def loader(*a):
            feats = osm.Features()
            feats.water += [sea, river]
            feats.water_class += ["ocean", "river"]
            return feats
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000), route=route,
                           dem=terrain.FunctionDEM(f, 10.0), osm_loader=loader)
        m.build()
        g = m.grids[1]
        sea_vals, river_vals = set(), set()
        for i, row in enumerate(g["rows"]):
            n = g["nn"] - i * g["step"]
            for j, v in enumerate(row):
                e = g["ew"] + j * g["step"]
                if 439100 < e < 441900 and 4378100 < n < 4383900:
                    sea_vals.add(round(v, 6))
                if 442510 < e < 442590 and 4378100 < n < 4383900:
                    river_vals.add(round(v, 6))
        self.assertEqual(sea_vals, {33.0})            # the cone is gone
        self.assertGreater(len(river_vals), 1)         # the river still slopes

    def test_map_reports_land_relief_and_notes_masking(self):
        def f(e, n):
            v = (e - 442000) * 0.2
            return v if v > 0 else v * 10 - 5000 * (abs(n - 4381000) < 30)  # sea floor plus a void streak
        route = routes.Route("Coast", [{"name": "t", "track": 1,
                                         "points": [geo.from_utm(442300, 4380500, 13), geo.from_utm(443500, 4381500, 13)]}])
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000), route=route,
                           dem=terrain.FunctionDEM(f, 10.0))
        m.build()
        self.assertEqual(m.summary["relief_m"][0], 0)
        self.assertGreaterEqual(m.route_stats["low_m"], 0)
        self.assertTrue(any("shown at sea level" in n for n in m.notes), m.notes)


# 2. routes across 180 degrees
def periodic_getter(defective=False):
    """Terrarium tiles of a surface that is continuous across 180 degrees (or, defective=True,
    a ramp inside every tile that does not match its neighbours, like Fiji near 180)."""
    def elev(z, x, y, c, r):
        if defective:
            return 100.0 + c * 1.5
        n = 2 ** z
        lon = (x + (c + 0.5) / 256.0) / n * 360.0 - 180.0
        return 300.0 + 150.0 * math.cos(math.radians(lon) * 3600)   # 0.1 degree waves

    def get(url):
        m = re.search(r"terrarium/(\d+)/(\d+)/(\d+)\.png$", url)
        if not m:
            raise net.NetworkError("offline in test: %s" % url)
        z, x, y = map(int, m.groups())
        rows = [b"".join(helpers.terrarium_rgb(elev(z, x, y, c, r)) for c in range(256)) for r in range(256)]
        return helpers.make_png(256, 256, rows, 2)
    return get


class Antimeridian(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_climb_stats_across_180_are_sane(self):
        gpx = write_gpx(os.path.join(self.tmp, "d.gpx"), [(-16.80, 179.98), (-16.79, -179.98)])
        code, out, err = run([gpx, "--json", "--no-osm", "--cache-dir", os.path.join(self.tmp, "c"),
                              "-o", os.path.join(self.tmp, "d.pdf")], getter=periodic_getter())
        self.assertEqual(code, 0, err)
        st = json.loads(out)["route"]
        self.assertLess(st["distance_m"], 5000)
        self.assertLess(st["high_m"], 460)            # the surface never goes above 450 m
        self.assertLess(st["gain_m"], 1500)           # was 61,260 m: the profile went round the world
        self.assertNotIn("defective", out)

    def test_mismatched_tiles_are_left_out_not_drawn_as_walls(self):
        gpx = write_gpx(os.path.join(self.tmp, "d.gpx"), [(-16.80, 179.98), (-16.79, -179.98)])
        pdf = os.path.join(self.tmp, "d.pdf")
        code, out, err = run([gpx, "--json", "--no-osm", "--cache-dir", os.path.join(self.tmp, "c"), "-o", pdf],
                             getter=periodic_getter(defective=True))
        self.assertEqual(code, 0, err)
        s = json.loads(out)
        self.assertTrue(any("defective" in n for n in s["notes"]), s["notes"])
        self.assertNotIn("gain_m", s["route"])
        with open(pdf, "rb") as f:
            text = b"".join(helpers.content_streams(f.read())).decode("latin-1")
        self.assertIn("elevation data for this sheet is defective", text)

    def test_seam_report(self):
        smooth = {(x, 0): [float(c % 256) + (x * 256) for c in range(256 * 256)] for x in range(3)}
        self.assertEqual(terrain.seam_report(smooth, list(smooth), 2), (0, 2))
        ramps = {(x, 0): [float(c % 256) * 2 for c in range(256 * 256)] for x in range(3)}
        self.assertEqual(terrain.seam_report(ramps, list(ramps), 2), (2, 2))

    def test_source_trench_repaired_but_cliffs_kept(self):
        tile = [500.0 + 0.5 * (k % 256) for k in range(256 * 256)]
        for r in range(256):
            for c in (113, 114):
                tile[r * 256 + c] -= 200.0
        self.assertEqual(terrain.repair_source_seams(tile), 1)
        self.assertLess(max(abs(tile[r * 256 + 113] - (500 + 0.5 * 113)) for r in range(256)), 1.0)
        cliff = [500.0 + (300.0 if (k % 256) > 120 + 10 * math.sin((k // 256) / 9.0) else 0.0)
                 for k in range(256 * 256)]  # a real, wiggly cliff
        before = list(cliff)
        self.assertEqual(terrain.repair_source_seams(cliff), 0)
        self.assertEqual(cliff, before)


# 3. panel layout: nothing in the margin overlaps
def full_features():
    f = osm.Features()
    f.ice.append([[(0, 0), (1, 0), (1, 1)]])
    return f


class Panel(unittest.TestCase):
    def check_page(self, paper, orientation, subtitle):
        pts = [geo.from_utm(440000 + k * 100, 4380000 + k * 60, 13) for k in range(120)]
        route = routes.Route("A rather long route name for a title", [{"name": "t", "track": 1, "points": pts}],
                             [{"name": "Camp", "lat": pts[5][0], "lon": pts[5][1]}])
        opts = render.MapOptions(title=route.name, subtitle=subtitle, units="m", paper=paper, scale=25000,
                                 orientation=orientation, max_pages=8)
        m = render.TopoMap(opts, route=route, dem=terrain.FunctionDEM(lambda e, n: 1000 + (e - 440000) * 0.05),
                           osm_loader=lambda *a: full_features())
        with TextRecorder() as rec:
            m.build()
        self.assertGreater(len(m.layout.sheets), 1)
        fy = lay.frame_box(paper, orientation)[1]
        by_page = {}
        for it in rec.items:
            if it[7] == 0 and it[2] < fy - lay.LABEL_BAND - 2:   # horizontal text in the bottom panel
                by_page.setdefault(it[0], []).append(it)
        self.assertTrue(by_page)
        for items in by_page.values():
            boxes = [(TextRecorder.box(it), it[3]) for it in items]
            for i in range(len(boxes)):
                for j in range(i + 1, len(boxes)):
                    self.assertFalse(overlaps(boxes[i][0], boxes[j][0]),
                                     "%r overlaps %r" % (boxes[i][1], boxes[j][1]))

    def test_portrait_multi_sheet_panel_has_no_overlaps(self):
        self.check_page("a4", "portrait", "Day 1 to 3, a party of four, permits checked at the ranger station")

    def test_letter_portrait_and_landscape(self):
        self.check_page("letter", "portrait", "")
        self.check_page("letter", "landscape", "Two days")


# 4. OpenStreetMap per sheet
class OsmPerSheet(unittest.TestCase):
    def test_areas_fetch_only_their_tiles_and_report_skips(self):
        get = helpers.fake_getter(mvt_bytes=mvt.encode({"water_name": []}))
        fetcher = net.CachedFetcher(tempfile.mkdtemp(), getter=get)
        a1 = (46.00, 7.00, 46.02, 7.02)
        a2 = (46.30, 7.40, 46.32, 7.42)           # 40 km away: the bbox of both would need ~600 tiles
        f = osm.fetch_features(fetcher, None, 14, lambda la, lo: (lo, la), areas=[a1, a2])
        tiles = [u for u in get.calls if u.endswith(".pbf")]
        self.assertLessEqual(len(tiles), 20)
        self.assertEqual(f.skipped, [])
        get2 = helpers.fake_getter(mvt_bytes=mvt.encode({"water_name": []}))
        f2 = osm.fetch_features(net.CachedFetcher(tempfile.mkdtemp(), getter=get2), None, 14,
                                lambda la, lo: (lo, la), areas=[a1, a2], max_tiles=len(tiles) - 1)
        self.assertEqual(f2.skipped, [1])

    def test_missing_sheets_are_named_without_no_osm_advice(self):
        pts = [geo.from_utm(440000 + k * 150, 4380000, 13) for k in range(200)]   # 30 km
        route = routes.Route("Long", [{"name": "t", "track": 1, "points": pts}])

        def loader(bbox, project, scale, areas=None):
            f = osm.Features()
            f.skipped = list(range(2, len(areas)))
            return f
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000, max_pages=12),
                           route=route, osm_loader=loader)
        doc = m.build()
        note = [n for n in m.notes if "OpenStreetMap" in n]
        self.assertEqual(len(note), 1)
        self.assertIn("sheets 3-%d" % len(m.layout.sheets), note[0])
        self.assertNotIn("--no-osm", note[0])
        text = b"".join(helpers.content_streams(doc.to_bytes())).decode("latin-1")
        self.assertIn("not shown on this sheet", text)


# 5. sheets along the route
class RouteSheets(unittest.TestCase):
    def test_every_sheet_holds_route_and_far_waypoint_gets_no_sheet(self):
        # an L: 25 km east, then 25 km north; plus a waypoint 30 km off the route
        line = [(400000 + k * 100.0, 5000000.0) for k in range(251)] + \
               [(425000.0, 5000000 + k * 100.0) for k in range(1, 251)]
        far = (400000.0, 5030000.0)
        L = lay.plan((400000, 5000000, 425000, 5030000), "m", "a4", scale=25000, max_pages=30,
                     lines=[line], wpts=[far])
        gw, gh = lay.frame_ground("a4", L.orientation, 25000)
        grid = lay.tile_area((399750, 4999750, 425250, 5030250), gw, gh, 300, line)
        self.assertLessEqual(len(L.sheets), len(grid))
        for s in L.sheets:
            self.assertTrue(any(s.contains(*p) for p in line), s)
        for p in line:
            self.assertTrue(any(s.contains(*p) for s in L.sheets), p)
        self.assertFalse(any(s.contains(*far) for s in L.sheets))
        self.assertTrue(L.sheets[0].contains(*line[0]))     # numbered in route order
        self.assertTrue(L.sheets[-1].contains(*line[-1]))
        for s in L.sheets:
            self.assertTrue(s.neighbors, s)

    def test_far_waypoint_listed_and_index_draws_waypoints(self):
        pts = [geo.from_utm(440000 + k * 150, 4380000, 13) for k in range(140)]   # 21 km
        near = geo.from_utm(445000, 4380300, 13)
        far = geo.from_utm(440000, 4420000, 13)
        route = routes.Route("Long", [{"name": "t", "track": 1, "points": pts}],
                             [{"name": "Near Camp", "lat": near[0], "lon": near[1]},
                              {"name": "Faraway Hut", "lat": far[0], "lon": far[1]}])
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000, max_pages=12), route=route)
        doc = m.build()
        self.assertTrue(any("Faraway Hut" in n and "left off" in n for n in m.notes), m.notes)
        index = helpers.content_streams(doc.to_bytes())[0].decode("latin-1")
        self.assertIn("index of sheets", index)
        self.assertIn("Near Camp", index)
        self.assertNotIn("Faraway Hut", index)


# 6. auto scale for --center areas
class AreaScale(unittest.TestCase):
    def test_five_km_area_picks_the_scale_that_just_fits(self):
        L = lay.plan((0, 0, 5000, 5000), "ft", "letter", pad=False)
        self.assertEqual(L.scale, 31680)
        gw, gh = lay.frame_ground("letter", L.orientation, L.scale)
        self.assertTrue(5000 <= gw < 6500 and 5000 <= gh < 6500, (gw, gh))
        self.assertEqual(L.notes, [])
        self.assertEqual(lay.plan((0, 0, 4000, 4000), "ft", "letter", pad=False).scale, 24000)
        self.assertEqual(lay.plan((0, 0, 5000, 5000), "m", "a4", pad=False).scale, 40000)

    def test_much_larger_cover_is_said(self):
        L = lay.plan((0, 0, 13000, 13000), "ft", "letter", pad=False)
        self.assertEqual(len(L.sheets), 1)
        self.assertTrue(L.notes and "more than" in L.notes[0], L.notes)

    def test_cli_center_five_km(self):
        code, out, err = run(["--center", "39.5827,-105.6688", "--size-km", "5", "--plan"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["scale"], "1:31,680")


# 7. labels
class Labels(unittest.TestCase):
    def test_duplicate_peak_names_merged(self):
        peaks = [("Mount Ngauruhoe", 2287.0, "volcano", (0.0, 0.0)), ("Mount Ngauruhoe", None, "peak", (300.0, 200.0)),
                 ("Mount Ngauruhoe", 2291.0, "peak", (9000.0, 0.0)), ("Other", 1500.0, "peak", (100.0, 0.0))]
        out = osm.dedupe_peaks(peaks)
        self.assertEqual(sorted((p[0], p[1]) for p in out),
                         [("Mount Ngauruhoe", 2287.0), ("Mount Ngauruhoe", 2291.0), ("Other", 1500.0)])

    def test_peak_labels_never_cover_summit_triangles(self):
        pts = [geo.from_utm(440000 + k * 50, 4380000, 13) for k in range(40)]
        route = routes.Route("R", [{"name": "t", "track": 1, "points": pts}])
        f = osm.Features()
        for k in range(12):   # a crowded ridge: summits 150 m apart, long names
            f.peaks.append(("Summit number %d of the ridge" % k, 3000.0 + k, "peak", (440600 + k * 150.0, 4380600)))
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000), route=route,
                           osm_loader=lambda *a: f)
        with TextRecorder() as rec:
            m.build()
        L = m.layout
        s = L.sheets[0]
        fx, fy, fw, fh = lay.frame_box(L.paper, L.orientation)
        k = lay.PT_PER_M / L.scale
        tris = [(fx + (p[3][0] - s.e0) * k, fy + (p[3][1] - s.n0) * k) for p in f.peaks]
        names = [it for it in rec.items if it[3].startswith("Summit number")]
        self.assertTrue(names)
        for it in names:
            b = TextRecorder.box(it)
            for x, y in tris:
                self.assertFalse(overlaps(b, (x - 2.6, y - 1.6, x + 2.6, y + 2.8)), it[3])


# 8. markers off the sheet, ticks at the edge
class OffSheet(unittest.TestCase):
    def test_start_label_only_on_its_sheet_and_ticks_inside(self):
        pts = [geo.from_utm(440000 + k * 100, 4380000, 13) for k in range(300)]   # 30 km east
        route = routes.Route("R", [{"name": "t", "track": 1, "points": pts}])
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000, max_pages=12, tick_every=0.5),
                           route=route)
        with TextRecorder() as rec:
            m.build()
        pages = []
        for it in rec.items:
            if not pages or pages[-1][0] != it[0]:
                pages.append((it[0], []))
            pages[-1][1].append(it)
        sheets = pages[1:]  # page 1 is the index
        self.assertEqual(len(sheets), len(m.layout.sheets))
        fx, fy, fw, fh = lay.frame_box("a4", m.layout.orientation)
        on_map = [[it for it in items if it[2] > fy] for _, items in sheets]   # not the legend
        starts = [i for i, items in enumerate(on_map) if any(it[3] == "Start" for it in items)]
        finishes = [i for i, items in enumerate(on_map) if any(it[3] == "Finish" for it in items)]
        self.assertEqual(starts, [0])
        self.assertEqual(finishes, [len(sheets) - 1])
        for _, items in sheets:
            for it in items:
                if re.fullmatch(r"\d+(\.\d+)?(, \d+(\.\d+)?)*", it[3]) and it[4] == 6.0:  # distance labels
                    b = TextRecorder.box(it)
                    self.assertTrue(fx <= b[0] and b[2] <= fx + fw and fy <= b[1] and b[3] <= fy + fh, it)


# 10. waterways
class Waterways(unittest.TestCase):
    def test_tunnel_waterways_skipped(self):
        line = [[(0, 2048), (4096, 2048)]]
        layers = mvt.decode(mvt.encode({"waterway": [
            (2, line, {"class": "stream", "brunnel": "tunnel", "name": "Culvert Brook"}),
            (2, line, {"class": "stream", "name": "Open Brook"})]}))
        f = osm.add_tile(osm.Features(), layers, 3000, 6000, 14, lambda lat, lon: (lon, lat))
        self.assertEqual(len(f.waterways), 1)
        self.assertEqual([n for n, c, p in f.waterway_names], ["Open Brook"])

    def test_river_centerline_cut_inside_lake(self):
        g = {"nx": 10, "ny": 10, "step": 10.0, "ew": 0.0, "nn": 100.0, "water_mask": bytearray(100)}
        for i in range(10):
            for j in range(3, 7):
                g["water_mask"][i * 10 + j] = 1   # a lake from x=30 to x=60
        pts = [(x * 5.0, 50.0) for x in range(19)]
        pieces = render.TopoMap._outside_water(pts, g)
        self.assertEqual(len(pieces), 2)
        self.assertTrue(all(p[0] <= 30 or p[0] >= 60 for piece in pieces for p in piece))
        self.assertEqual(render.TopoMap._outside_water(pts, {}), [pts])


# 11. too many pages: advice that works
class TooManyPages(unittest.TestCase):
    def test_suggested_scale_fits_and_is_not_the_one_in_use(self):
        line = [(400000 + k * 100.0, 5000000 + 30 * math.sin(k / 20.0)) for k in range(800)]   # 80 km
        with self.assertRaises(lay.TooBig) as cm:
            lay.plan((400000, 4999970, 479900, 5000030), "m", "a4", scale=25000, max_pages=4, lines=[line])
        msg = str(cm.exception)
        m = re.search(r"--scale 1:([\d,]+) \((\d+) sheets?\)", msg)
        self.assertTrue(m, msg)
        s = int(m.group(1).replace(",", ""))
        self.assertNotEqual(s, 25000)
        self.assertEqual(len(lay.plan((400000, 4999970, 479900, 5000030), "m", "a4", scale=s, max_pages=4,
                                      lines=[line]).sheets), int(m.group(2)))
        self.assertLessEqual(int(m.group(2)), 4)
        n = int(re.search(r"--max-pages (\d+) \(makes", msg).group(1))
        self.assertEqual(len(lay.plan((400000, 4999970, 479900, 5000030), "m", "a4", scale=25000, max_pages=30,
                                      lines=[line]).sheets), n)


# 12. cosmetics
class Cosmetic(unittest.TestCase):
    def test_titles_from_file_names(self):
        self.assertEqual(routes.pretty_name("Mont_Buet_ROUTE"), "Mont Buet Route")
        self.assertEqual(routes.pretty_name("Hudson Highlands 2013-10-13.kml"), "Hudson Highlands 2013-10-13")
        self.assertEqual(routes.pretty_name("GR20 North"), "GR20 North")
        self.assertEqual(routes.pretty_name("TMB"), "TMB")
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "x.kml")
        with open(path, "w") as f:
            f.write('<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>Hike 2013-10-13.kml</name>'
                    '<Placemark><name>Hudson Highlands Hike</name><LineString><coordinates>-73.98,41.4 '
                    '-73.97,41.41</coordinates></LineString></Placemark></Document></kml>')
        self.assertEqual(routes.load_route(path).name, "Hudson Highlands Hike")

    def test_short_distances(self):
        m = render.TopoMap(render.MapOptions(units="ft"))
        self.assertEqual(m.dist_text(23), "75 ft")
        self.assertEqual(m.dist_text(5000), "3.1 mi")
        m.o.units = "m"
        self.assertEqual(m.dist_text(23), "23 m")
        self.assertEqual(m.dist_text(2300), "2.3 km")

    def test_no_grid_line_on_the_neatline(self):
        m = render.TopoMap(render.MapOptions(units="m", paper="a4", scale=25000))
        m.layout = lay.Layout(25000, "a4", "portrait", [], False)
        sheet = lay.Sheet(440000, 4380000, 444000, 4385000)    # every edge on a 1,000 m line
        fx, fy, fw, fh = frame = lay.frame_box("a4", "portrait")
        k = lay.PT_PER_M / 25000

        def P(e, n):
            return (fx + (e - sheet.e0) * k, fy + (n - sheet.n0) * k)
        c = pdfgen.Canvas(595, 842)
        drawn = []
        with mock.patch.object(pdfgen.Canvas, "polyline", lambda self, pts, close=False: drawn.append(pts)):
            m._draw_utm_grid(c, sheet, P, frame)
        self.assertTrue(drawn)
        for pts in drawn:
            for x, y in pts:
                if pts[0][0] == pts[-1][0]:
                    self.assertTrue(fx + 1 < x < fx + fw - 1)
                else:
                    self.assertTrue(fy + 1 < y < fy + fh - 1)


if __name__ == "__main__":
    unittest.main()
