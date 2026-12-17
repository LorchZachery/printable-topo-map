"""GPX, KML and GeoJSON parsing."""
import os
import tempfile
import unittest

from helpers import FIXTURES
import routes


def fx(name):
    return os.path.join(FIXTURES, name)


class GPX(unittest.TestCase):
    def test_tracks_segments_routes_waypoints(self):
        r = routes.load_route(fx("loop.gpx"))
        self.assertEqual(r.name, "Test Loop")
        self.assertEqual(len(r.lines), 3)  # two track segments + one route
        self.assertEqual(r.lines[0]["name"], "Loop Track")
        self.assertEqual(r.lines[0]["track"], r.lines[1]["track"])  # same track
        self.assertNotEqual(r.lines[0]["track"], r.lines[2]["track"])
        self.assertEqual(r.lines[0]["points"][0], (46.85, -121.76))
        self.assertEqual([w["name"] for w in r.waypoints], ["Trailhead", "Lake & Camp"])

    def test_real_file(self):
        r = routes.load_route(fx("mount-bierstadt.gpx"))
        self.assertEqual(r.name, "Mount Bierstadt")
        self.assertEqual(len(r.lines), 1)
        self.assertGreater(len(r.lines[0]["points"]), 400)
        self.assertEqual(len(r.waypoints), 2)

    def test_gpx_10_namespace_and_no_name(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "my_hike-day.gpx")
            with open(p, "w") as f:
                f.write('<gpx version="1.0" xmlns="http://www.topografix.com/GPX/1/0"><trk><trkseg>'
                        '<trkpt lat="1" lon="2"/><trkpt lat="1.1" lon="2.1"/><trkpt lat="bad" lon="2"/>'
                        '</trkseg></trk></gpx>')
            r = routes.load_route(p)
            self.assertEqual(r.name, "My Hike Day")
            self.assertEqual(len(r.lines[0]["points"]), 2)


class KML(unittest.TestCase):
    def test_linestring_gx_track_and_points(self):
        r = routes.load_route(fx("route.kml"))
        self.assertEqual(r.name, "KML Test")
        self.assertEqual([ln["name"] for ln in r.lines], ["Ridge line", "Recorded"])
        self.assertEqual(r.lines[0]["points"], [(39.59, -105.70), (39.585, -105.69), (39.583, -105.68)])
        self.assertEqual(r.lines[1]["points"], [(39.583, -105.68), (39.582, -105.67)])
        self.assertEqual(r.waypoints, [{"name": "Summit", "lat": 39.5825, "lon": -105.669}])


class GeoJSON(unittest.TestCase):
    def test_feature_collection(self):
        r = routes.load_route(fx("route.geojson"))
        self.assertEqual([ln["name"] for ln in r.lines], ["Day 1", "Day 2", "Day 2"])
        self.assertEqual(r.lines[0]["points"][0], (45.97, 7.65))
        self.assertEqual(len(r.waypoints), 1)  # the out-of-range point is dropped
        self.assertEqual(r.waypoints[0]["name"], "Hut")

    def test_bare_geometry(self):
        r = routes.parse_geojson({"type": "LineString", "coordinates": [[1, 2], [3, 4]]})
        self.assertEqual(r.lines[0]["points"], [(2, 1), (4, 3)])


class Errors(unittest.TestCase):
    def write(self, name, text):
        d = tempfile.mkdtemp()
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_bad_inputs(self):
        cases = [("x.gpx", "<gpx><trk></trk></gpx>", "no track"),
                 ("x.gpx", "<gpx><trk>", "not valid XML"),
                 ("x.xml", "<html></html>", "unrecognized"),
                 ("x.geojson", "{bad json", "not valid GeoJSON"),
                 ("x.kmz", "PK...", "KMZ")]
        for name, text, msg in cases:
            with self.assertRaises(routes.RouteError) as cm:
                routes.load_route(self.write(name, text))
            self.assertIn(msg, str(cm.exception))
        with self.assertRaises(routes.RouteError):
            routes.load_route("/nonexistent/route.gpx")


if __name__ == "__main__":
    unittest.main()
