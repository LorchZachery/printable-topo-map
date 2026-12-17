"""PNG decoding, Terrarium elevations and DEM sampling, vector tile decoding, OSM classification."""
import gzip
import os
import tempfile
import unittest

import helpers
import geo
import mvt
import net
import osm
import terrain


class PNG(unittest.TestCase):
    def test_all_filters_and_color_types(self):
        w, h = 7, 9
        rgb = [bytes((x * 31 + y * 17 + c * 5) % 256 for x in range(w) for c in range(3)) for y in range(h)]
        for filt in (0, 1, 2, 3, 4):
            png = helpers.make_png(w, h, rgb, 2, filters=(filt,))
            W, H, ch, rows = terrain.decode_png(png)
            self.assertEqual((W, H, ch), (w, h, 3))
            self.assertEqual([bytes(r) for r in rows], rgb, "filter %d" % filt)
        rgba = [bytes(v for x in range(w) for v in (x, y, 200, 255)) for y in range(h)]
        W, H, ch, rows = terrain.decode_png(helpers.make_png(w, h, rgba, 6, filters=(4, 3)))
        self.assertEqual(ch, 4)
        self.assertEqual(bytes(rows[3][:8]), bytes([0, 3, 200, 255, 1, 3, 200, 255]))
        pal = bytes([10, 20, 30, 40, 50, 60])
        W, H, ch, rows = terrain.decode_png(helpers.make_png(2, 1, [bytes([1, 0])], 3, palette=pal))
        self.assertEqual((ch, bytes(rows[0])), (3, bytes([40, 50, 60, 10, 20, 30])))

    def test_bad_png(self):
        with self.assertRaises(terrain.PNGError):
            terrain.decode_png(b"GIF89a")
        png = helpers.make_png(2, 2, [b"\x00" * 6] * 2, 2)
        with self.assertRaises(terrain.PNGError):
            terrain.decode_png(png[:40])  # truncated

    def test_terrarium_formula(self):
        for elev in (-412.5, 0.0, 1234.25, 4287.5, 8848.0):
            rgb = helpers.terrarium_rgb(elev)
            png = helpers.make_png(1, 1, [rgb], 2)
            _, _, vals = terrain.terrarium_elevations(png)
            self.assertAlmostEqual(vals[0], elev, places=2)
        # R*256 + G + B/256 - 32768 with R=128, G=0, B=0 is sea level
        _, _, vals = terrain.terrarium_elevations(helpers.make_png(1, 1, [bytes([128, 0, 0])], 2))
        self.assertEqual(vals[0], 0.0)


class DEMSampling(unittest.TestCase):
    def fetcher(self):
        d = tempfile.mkdtemp()
        return net.CachedFetcher(d, getter=helpers.fake_getter())

    def test_point_and_grid_sampling_match_the_surface(self):
        z = 14
        dem = terrain.TerrariumDEM(self.fetcher(), z)
        lat, lon = 39.58, -105.67
        px, py = geo.mercator_px(lat, lon, z)
        got = dem.sample_points([(lat, lon)])[0]
        # pixel centers are at +0.5; bilinear on a smooth surface is near the true value
        self.assertAlmostEqual(got, helpers.synthetic_elevation(px, py, z), delta=0.3)
        e, n, zone, south, _ = geo.to_utm(lat, lon)
        rows = dem.grid(zone, south, e - 500, n + 500, 10.0, 101, 101)
        self.assertEqual((len(rows), len(rows[0])), (101, 101))
        for (i, j) in ((0, 0), (50, 50), (100, 100), (13, 77), (99, 3)):
            la, lo = geo.from_utm(e - 500 + j * 10, n + 500 - i * 10, zone, south)
            x, y = geo.mercator_px(la, lo, z)
            self.assertAlmostEqual(rows[i][j], helpers.synthetic_elevation(x, y, z), delta=0.5)

    def test_tiles_are_cached_on_disk(self):
        d = tempfile.mkdtemp()
        getter = helpers.fake_getter()
        f = net.CachedFetcher(d, getter=getter)
        terrain.TerrariumDEM(f, 12).sample_points([(39.58, -105.67)])
        n = len(getter.calls)
        self.assertGreater(n, 0)
        f2 = net.CachedFetcher(d, getter=getter, offline=True)
        terrain.TerrariumDEM(f2, 12).sample_points([(39.58, -105.67)])
        self.assertEqual(len(getter.calls), n)
        self.assertTrue(os.path.isdir(os.path.join(d, "terrarium", "12")))

    def test_zoom_for_scale(self):
        self.assertEqual(terrain.zoom_for_scale(24000), 14)
        self.assertEqual(terrain.zoom_for_scale(50000), 13)
        self.assertEqual(terrain.zoom_for_scale(100000), 12)


class VectorTiles(unittest.TestCase):
    def test_spec_geometry_examples(self):
        # MVT 2.1 spec section 4.3.5 examples
        self.assertEqual(mvt.decode_geometry([9, 50, 34]), [[(25, 17)]])
        self.assertEqual(mvt.decode_geometry([9, 4, 4, 18, 0, 16, 16, 0]), [[(2, 2), (2, 10), (10, 10)]])
        poly = mvt.decode_geometry([9, 6, 12, 18, 10, 12, 24, 44, 15])
        self.assertEqual(poly, [[(3, 6), (8, 12), (20, 34), (3, 6)]])
        multi = mvt.decode_geometry([17, 10, 14, 3, 9])
        self.assertEqual(multi, [[(5, 7)], [(3, 2)]])

    def test_round_trip_and_gzip(self):
        layers = {"transportation": [(2, [[(0, 0), (100, 50), (4096, 4096)]], {"class": "path", "subclass": "path"})],
                  "mountain_peak": [(1, [[(2048, 2048)]], {"name": "Test Peak", "ele": 4287, "class": "peak",
                                                            "neg": -5, "f": 1.5, "b": True})],
                  "water": [(3, [[(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]], {"class": "lake"})]}
        data = mvt.encode(layers)
        for blob in (data, gzip.compress(data)):
            out = mvt.decode(blob)
            self.assertEqual(set(out), set(layers))
            peak = out["mountain_peak"]["features"][0]
            self.assertEqual(peak["props"], {"name": "Test Peak", "ele": 4287, "class": "peak",
                                             "neg": -5, "f": 1.5, "b": True})
            self.assertEqual(peak["geometry"], [[(2048, 2048)]])
            self.assertEqual(out["transportation"]["features"][0]["geometry"],
                             [[(0, 0), (100, 50), (4096, 4096)]])
            self.assertEqual(out["water"]["features"][0]["geometry"][0][-1], (0, 0))
            self.assertEqual(out["water"]["extent"], 4096)

    def test_corrupt_tiles_raise(self):
        data = mvt.encode({"water": [(3, [[(0, 0), (10, 0), (10, 10), (0, 0)]], {"class": "lake"})]})
        for bad in (data[:-3], b"\x1a\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff", b"\x0b"):
            with self.assertRaises(mvt.MVTError):
                mvt.decode(bad)
        with self.assertRaises(mvt.MVTError):
            mvt.decode_geometry([10, 2, 2])  # LineTo before MoveTo

    def test_osm_classification(self):
        data = mvt.encode({
            "transportation": [(2, [[(0, 0), (4096, 4096)]], {"class": "path", "subclass": "footway"}),
                               (2, [[(0, 10), (50, 10)]], {"class": "rail"})],
            "transportation_name": [(2, [[(0, 0), (4096, 4096)]], {"class": "path", "name": "Ridge Trail",
                                                                   "name_en": "Ridge Trail"})],
            "mountain_peak": [(1, [[(2048, 2048)]], {"name": "Test Peak", "ele": 4287, "class": "peak"})],
            "landcover": [(3, [[(0, 0), (100, 0), (100, 100), (0, 0)]], {"class": "wood"})],
            "water": [(3, [[(-64, -64), (100, -64), (100, 100), (-64, -64)]], {"class": "lake"})],
            "waterway": [(2, [[(0, 0), (10, 10)]], {"class": "stream", "intermittent": 1, "name": "Dry Creek"})],
            "park": [(3, [[(-64, 50), (500, 50), (500, 500), (-64, 50)]], {"class": "wilderness", "name": "W"})],
            "place": [(1, [[(5, 5)]], {"class": "village", "name": "Smallville"}),
                      (1, [[(5, 5)]], {"class": "suburb", "name": "Ignored"})],
            "water_name": [(1, [[(30, 30)]], {"class": "lake", "name:latin": "Blue Lake"})]})
        feats = osm.Features()
        osm.add_tile(feats, mvt.decode(data), 3381, 6226, 14, lambda la, lo: (lo, la))
        c = feats.counts()
        self.assertEqual(c["roads"], 1)  # rail is skipped
        self.assertEqual(feats.roads[0][:2], ("path", "footway"))
        self.assertEqual(feats.road_names[0][0], "Ridge Trail")
        self.assertEqual(feats.peaks[0][:3], ("Test Peak", 4287.0, "peak"))
        self.assertEqual((c["wood"], c["water"], c["waterways"], c["places"]), (1, 1, 1, 1))
        self.assertTrue(feats.waterways[0][1])  # intermittent
        self.assertEqual(feats.water_names[0][0], "Blue Lake")
        # the peak at the tile center converts to the right lon/lat
        lon, lat = geo.tile_to_lonlat(3381.5, 6226.5, 14)
        self.assertAlmostEqual(feats.peaks[0][3][0], lon, places=9)
        self.assertAlmostEqual(feats.peaks[0][3][1], lat, places=9)
        # outline segments that run inside the tile buffer are dropped (neighbor tile draws them)
        for pts in feats.water_edges:
            self.assertFalse(all(x <= geo.tile_to_lonlat(3381, 6226, 14)[0] for x, _ in pts))

    def test_outline_parts(self):
        ring = [(-64, -64), (100, -64), (100, 100), (-64, 100), (-64, -64)]
        parts = osm._outline_parts(ring, 4096)
        self.assertEqual(parts, [[(100, -64), (100, 100), (-64, 100)]])

    def test_feature_name_preference(self):
        self.assertEqual(osm.feature_name({"name": "Local", "name_en": "English"}), "English")
        self.assertEqual(osm.feature_name({"name": "Local", "name:latin": "Latin"}), "Latin")
        self.assertEqual(osm.feature_name({}), "")


if __name__ == "__main__":
    unittest.main()
