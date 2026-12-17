"""WGS84 UTM conversion against published values, plus round trips and zone rules."""
import math
import unittest

import helpers  # noqa: F401  (sets sys.path)
import geo


class KnownPoints(unittest.TestCase):
    def test_geographiclib_geoconvert_example(self):
        # GeographicLib GeoConvert documentation: "33.3 44.4" -> "38n 444140.54 3684706.36"
        e, n, zone, south, _ = geo.to_utm(33.3, 44.4)
        self.assertEqual((zone, south), (38, False))
        self.assertAlmostEqual(e, 444140.54, places=2)
        self.assertAlmostEqual(n, 3684706.36, places=2)

    def test_cn_tower(self):
        # Wikipedia's UTM example: CN Tower 43d38'33.24"N 79d23'13.7"W -> 17T 630084 4833438
        lat = 43 + 38 / 60 + 33.24 / 3600
        lon = -(79 + 23 / 60 + 13.7 / 3600)
        e, n, zone, south, _ = geo.to_utm(lat, lon)
        self.assertEqual(zone, 17)
        self.assertEqual(geo.latitude_band(lat), "T")
        self.assertEqual(round(e), 630084)
        self.assertEqual(int(n), 4833438)

    def test_central_meridian_values(self):
        e, n, _, _, gamma = geo.to_utm(0.0, 3.0)
        self.assertAlmostEqual(e, 500000.0, places=6)
        self.assertAlmostEqual(n, 0.0, places=6)
        self.assertAlmostEqual(gamma, 0.0, places=9)
        # k0 times the WGS84 meridian arc to 45N (4,984,944.378 m)
        _, n45, _, _, _ = geo.to_utm(45.0, 3.0)
        self.assertAlmostEqual(n45, 0.9996 * 4984944.378, delta=0.01)

    def test_southern_hemisphere_false_northing(self):
        e, n, zone, south, _ = geo.to_utm(-0.000001, 3.0)
        self.assertTrue(south)
        self.assertAlmostEqual(n, 10000000.0, delta=0.2)
        e, n, zone, south, _ = geo.to_utm(-33.8568, 151.2153)  # Sydney
        self.assertEqual((zone, south), (56, True))
        # mirror symmetry: same latitude north and south differ only by the false northing
        n_north = geo.to_utm(33.8568, 151.2153)[1]
        self.assertAlmostEqual(n, 10000000.0 - n_north, places=6)

    def test_convergence_sign(self):
        # west of the central meridian in the north: grid north is west of true north (gamma < 0)
        self.assertLess(geo.to_utm(39.58, -105.67)[4], 0)
        self.assertGreater(geo.to_utm(39.58, -104.3)[4], 0)
        self.assertLess(geo.to_utm(-39.58, -104.3)[4], 0)
        # approximate formula gamma ~ dlon * sin(lat) close to the meridian
        g = geo.to_utm(45.0, 4.0)[4]
        self.assertAlmostEqual(g, math.degrees(math.atan(math.tan(math.radians(1)) * math.sin(math.radians(45)))),
                               delta=0.002)


class RoundTrip(unittest.TestCase):
    def test_round_trip_many_points(self):
        for lat in (-79.5, -45.2, -10.0, 0.5, 23.4, 39.58, 61.0, 83.9):
            for lon in (-179.9, -105.67, -0.1, 0.0, 7.65, 44.4, 151.2, 179.9):
                e, n, z, s, _ = geo.to_utm(lat, lon)
                la, lo = geo.from_utm(e, n, z, s)
                self.assertAlmostEqual(la, lat, places=9)
                self.assertAlmostEqual(lo, lon, places=9)

    def test_forced_zone_far_from_meridian(self):
        # a map that straddles a zone edge keeps one zone; accuracy must hold 4 degrees out
        e, n, z, s, _ = geo.to_utm(39.5, -110.0, zone=13)
        self.assertEqual(z, 13)
        la, lo = geo.from_utm(e, n, 13, False)
        self.assertAlmostEqual(la, 39.5, places=8)
        self.assertAlmostEqual(lo, -110.0, places=8)


class Zones(unittest.TestCase):
    def test_standard_and_exception_zones(self):
        self.assertEqual(geo.utm_zone(39.6, -105.7), 13)
        self.assertEqual(geo.utm_zone(51.5, -0.12), 30)
        self.assertEqual(geo.utm_zone(51.5, 0.12), 31)
        self.assertEqual(geo.utm_zone(60.4, 5.3), 32)   # Bergen, Norway exception
        self.assertEqual(geo.utm_zone(78.2, 15.6), 33)  # Svalbard
        self.assertEqual(geo.utm_zone(78.2, 8.0), 31)
        self.assertEqual(geo.utm_zone(0, 180.0), 1)
        self.assertEqual(geo.utm_zone(0, 179.99), 60)

    def test_cli(self):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(geo.main(["33.3", "44.4"]), 0)
        self.assertIn("zone 38N", buf.getvalue())
        self.assertIn("444140.5 mE 3684706.4 mN", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            geo.main(["--utm", "38N", "444140.54", "3684706.36"])
        lat, lon = map(float, buf.getvalue().split(","))
        self.assertAlmostEqual(lat, 33.3, places=5)
        self.assertAlmostEqual(lon, 44.4, places=5)


class Mercator(unittest.TestCase):
    def test_tile_math(self):
        x, y = geo.mercator_px(0, 0, 0)
        self.assertAlmostEqual(x, 128)
        self.assertAlmostEqual(y, 128)
        lon, lat = geo.tile_to_lonlat(0, 0, 0)
        self.assertAlmostEqual(lon, -180)
        self.assertAlmostEqual(lat, geo.MAX_MERCATOR_LAT, places=6)
        # round trip a point through pixel space
        px, py = geo.mercator_px(39.58, -105.67, 14)
        lon, lat = geo.tile_to_lonlat(px / 256, py / 256, 14)
        self.assertAlmostEqual(lat, 39.58, places=9)
        self.assertAlmostEqual(lon, -105.67, places=9)
        self.assertAlmostEqual(geo.ground_resolution(0, 0), 156543.03, places=1)

    def test_haversine(self):
        # one degree of latitude on the mean sphere
        self.assertAlmostEqual(geo.haversine_m(0, 0, 1, 0), 111195, delta=2)
        self.assertEqual(geo.haversine_m(10, 10, 10, 10), 0)


if __name__ == "__main__":
    unittest.main()
