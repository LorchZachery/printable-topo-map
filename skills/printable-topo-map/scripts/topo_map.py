#!/usr/bin/env python3
"""Make a print-ready PDF topographic map from a GPX/KML/GeoJSON route or a center point.

Contours and shaded relief come from AWS Terrain Tiles; trails, roads, water and names
from OpenStreetMap (OpenFreeMap vector tiles). Output is a vector PDF (Letter or A4) at
a standard scale with a UTM grid, scale bars and notes; long routes are split into
overlapping sheets with an index page. Standard library only.

Examples:
  python3 topo_map.py route.gpx
  python3 topo_map.py route.gpx --scale 1:24000 --paper letter -o hike.pdf
  python3 topo_map.py --center 39.5827,-105.6688 --size-km 5 --title "Mount Bierstadt"
  python3 topo_map.py route.kml --plan          # layout only, no downloads

Exit codes: 0 map written; 1 bad input or options; 2 elevation data could not be
downloaded (offline, blocked or server error).
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import layout as lay  # noqa: E402
import net  # noqa: E402
import osm  # noqa: E402
import render  # noqa: E402
import routes  # noqa: E402
import terrain  # noqa: E402

# Coarse outlines (lat, lon) of places where feet and Letter paper are the default. Accurate to a few km
# at the borders: enough to keep Vancouver, Toronto, Montreal, Tijuana and Whitehorse out.
US_POLYGONS = [
    [(48.4, -125.0), (49.0, -123.3), (49.0, -95.15), (49.38, -95.15), (48.0, -89.5), (47.5, -85.0),
     (46.5, -84.5), (45.9, -83.5), (43.0, -82.4), (42.05, -83.15), (41.8, -82.6), (42.6, -79.8),
     (42.9, -78.9), (43.3, -79.05), (43.6, -78.0), (44.1, -76.4), (45.0, -74.7), (45.0, -71.5),
     (45.3, -71.0), (47.4, -69.2), (47.1, -67.8), (45.0, -67.0), (44.6, -66.8), (41.0, -69.5),
     (35.0, -75.0), (31.0, -80.5), (25.5, -79.8), (24.3, -80.0), (24.4, -82.0), (29.5, -85.0),
     (28.8, -89.0), (28.0, -93.0), (26.0, -97.0), (25.85, -97.15), (25.88, -97.55), (26.4, -99.0), (27.5, -99.5),
     (29.4, -101.0), (29.8, -102.4), (29.0, -103.2), (29.8, -104.5), (31.70, -106.40), (31.78, -106.53), (31.78, -108.2), (31.33, -108.2),
     (31.33, -111.07), (32.49, -114.8), (32.72, -114.72), (32.53, -117.12), (32.4, -118.0),
     (34.0, -121.5), (40.0, -125.0)],                                   # contiguous US
    [(71.6, -170.0), (71.6, -141.0), (54.0, -141.0), (54.0, -170.0)],  # Alaska west of 141W
    [(60.3, -141.0), (59.9, -139.0), (59.8, -135.4), (58.9, -133.4), (57.0, -131.9), (56.0, -130.0),
     (54.6, -130.0), (54.6, -133.5), (57.0, -136.5), (58.2, -137.0), (59.5, -141.0)],  # SE Alaska
]
US_BOXES = [  # (south, west, north, east)
    (51.0, -180.0, 55.5, -155.0), (51.0, 172.0, 53.5, 180.0),       # Aleutians, both sides of 180
    (18.5, -161.0, 22.5, -154.5),                                     # Hawaii
    (17.6, -67.5, 18.6, -65.2), (17.6, -65.1, 18.5, -64.5),           # Puerto Rico, US Virgin Islands
    (13.2, 144.5, 15.4, 146.0)]                                       # Guam, Northern Mariana Islands


def _in_polygon(lat, lon, poly):
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def in_us(lat, lon):
    lon = ((lon + 180) % 360) - 180
    return (any(s <= lat <= n and w <= lon <= e for s, w, n, e in US_BOXES)
            or any(_in_polygon(lat, lon, p) for p in US_POLYGONS))


def parse_center(text):
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*$", text or "")
    if not m:
        raise ValueError("--center must look like 39.5827,-105.6688 (lat,lon in decimal degrees)")
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("--center is out of range: lat -90..90, lon -180..180")
    return lat, lon


def parse_size(text):
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:[x,]\s*(\d+(?:\.\d+)?))?\s*$", text or "")
    if not m:
        raise ValueError("--size-km must look like 5 or 6x4 (width x height in km)")
    w = float(m.group(1))
    h = float(m.group(2)) if m.group(2) else w
    if not (0.1 <= w <= 200 and 0.1 <= h <= 200):
        raise ValueError("--size-km must be between 0.1 and 200 km")
    return w * 1000, h * 1000


class LazyTerrarium:
    """Terrarium elevation whose zoom is picked from the map scale once the layout is known."""

    source = terrain.TERRARIUM_SOURCE

    def __init__(self, fetcher, scale_fn):
        self.fetcher, self.scale_fn, self.inner = fetcher, scale_fn, None

    def _get(self):
        if self.inner is None:
            self.inner = terrain.TerrariumDEM(self.fetcher, terrain.zoom_for_scale(self.scale_fn()))
        return self.inner

    def resolution_m(self, lat):
        return self._get().resolution_m(lat)

    def grid(self, *args, **kw):
        return self._get().grid(*args, **kw)

    def sample_points(self, pts):
        return self._get().sample_points(pts)

    @property
    def last_seams(self):
        return self._get().last_seams

    @property
    def seams_repaired(self):
        return self._get().seams_repaired

    @staticmethod
    def attribution(bbox):
        return terrain.TerrariumDEM.attribution(bbox)


def build_parser():
    ap = argparse.ArgumentParser(
        prog="topo_map.py",
        description="Make a printable topographic map (PDF) from a GPX/KML/GeoJSON route or a center point.",
        epilog="Exit codes: 0 ok, 1 bad input/options or map too big, 2 elevation download failed (offline?) "
               "or corrupt data. Downloaded tiles are cached in %s (override with --cache-dir or "
               "$PRINTABLE_TOPO_CACHE); --clear-cache deletes them. Map data can be wrong or out of date; "
               "carry a compass and a current map." % net.default_cache_dir())
    ap.add_argument("route", nargs="?", help="GPX, KML or GeoJSON file (tracks, routes, lines, waypoints)")
    ap.add_argument("--center", help="map center as LAT,LON instead of a route file")
    ap.add_argument("--size-km", default="4", help="area for --center: W or WxH in km (default 4)")
    ap.add_argument("-o", "--output", help="output PDF path (default: <route name>-topo.pdf)")
    ap.add_argument("--title", help="map title (default: name from the file)")
    ap.add_argument("--subtitle", default="", help="extra line under the title (e.g. dates, party)")
    ap.add_argument("--scale", default="auto",
                    help="auto (default) or 1:24000, 1:25000, 1:50000, 1:62500, 1:100000 (any 1:N works)")
    ap.add_argument("--paper", choices=["auto", "letter", "a4"], default="auto",
                    help="paper size (auto: Letter in the US, A4 elsewhere)")
    ap.add_argument("--orientation", choices=["auto", "portrait", "landscape"], default="auto")
    ap.add_argument("--units", choices=["auto", "ft", "m"], default="auto",
                    help="elevation/distance units (auto: feet and miles in the US, meters and km elsewhere)")
    ap.add_argument("--grid", choices=["utm", "latlon", "both", "none"], default="utm",
                    help="coordinate grid drawn on the map (default utm)")
    ap.add_argument("--interval", type=float, help="contour interval in --units (default: from scale and terrain)")
    ap.add_argument("--tick-every", type=float, help="distance marker spacing in mi or km (default: automatic)")
    ap.add_argument("--max-pages", type=int, default=8,
                    help="most sheets to make (default 8, at most %d); with --scale auto a smaller scale is "
                         "tried first" % lay.HARD_MAX_SHEETS)
    ap.add_argument("--overlap-mm", type=float, default=12.0, help="overlap between sheets on paper (default 12)")
    ap.add_argument("--no-osm", action="store_true", help="skip OpenStreetMap trails, roads, water and names")
    ap.add_argument("--no-hillshade", action="store_true", help="no shaded relief background")
    ap.add_argument("--no-contours", action="store_true", help="no contour lines")
    ap.add_argument("--no-elevation", action="store_true",
                    help="no elevation download at all (no contours or relief; track, grid and OSM only)")
    ap.add_argument("--cache-dir", help="tile cache (default ~/.cache/printable-topo-map or $PRINTABLE_TOPO_CACHE)")
    ap.add_argument("--clear-cache", action="store_true",
                    help="delete the tile cache (and exit when no route or --center is given)")
    ap.add_argument("--offline", action="store_true", help="use cached tiles only; never download")
    ap.add_argument("--plan", action="store_true", help="print scale, paper and sheets as JSON and stop (no downloads)")
    ap.add_argument("--date", help="date printed on the map (default today, YYYY-MM-DD)")
    ap.add_argument("--json", action="store_true", help="print a JSON summary instead of text")
    ap.add_argument("-q", "--quiet", action="store_true", help="no progress messages")
    return ap


def main(argv=None, getter=None):
    ap = build_parser()
    a = ap.parse_args(argv)

    def log(msg):
        if not a.quiet:
            print(msg, file=sys.stderr)

    def fail(msg, code=1):
        print("error: " + msg, file=sys.stderr)
        return code

    if a.clear_cache:
        cache_dir = a.cache_dir or net.default_cache_dir()
        files, size = net.clear_cache(cache_dir)
        print("Cleared the tile cache %s: deleted %d file(s), %.1f MB." % (cache_dir, files, size / 1e6))
        if not a.route and not a.center:
            return 0
    if bool(a.route) == bool(a.center):
        return fail("give a route file or --center LAT,LON (not both)")
    route_notes = []
    try:
        route, area = None, None
        if a.route:
            route = routes.load_route(a.route)
            route_notes = routes.clean_route(route)
            for n in route_notes:
                log("note: " + n)
            pts = route.all_points()
            clat = sum(p[0] for p in pts) / len(pts)
            ref = pts[0][1]
            clon = sum(terrain.unwrap_lon(p[1], ref) for p in pts) / len(pts)  # continuous across 180
            clon = ((clon + 180) % 360) - 180
        else:
            clat, clon = parse_center(a.center)
            w, h = parse_size(a.size_km)
            area = (clat, clon, w, h)
        scale = None if a.scale == "auto" else lay.parse_scale(a.scale)
        if a.interval is not None and a.interval <= 0:
            raise ValueError("--interval must be positive")
        if a.tick_every is not None and a.tick_every < 0:
            raise ValueError("--tick-every must be positive (or 0 for automatic)")
        if a.overlap_mm is not None and not 0 <= a.overlap_mm <= 60:
            raise ValueError("--overlap-mm must be between 0 and 60")
        if a.date is not None:
            try:
                datetime.date.fromisoformat(a.date)
            except ValueError:
                raise ValueError("--date must be YYYY-MM-DD, got %r" % a.date)
        if not 1 <= a.max_pages <= lay.HARD_MAX_SHEETS:
            raise ValueError("--max-pages must be between 1 and %d" % lay.HARD_MAX_SHEETS)
    except (routes.RouteError, ValueError) as e:
        return fail(str(e))
    if not -80 <= clat <= 84:
        return fail("UTM maps cover 80S to 84N; this area is at latitude %.1f" % clat)
    us = in_us(clat, clon)
    units = a.units if a.units != "auto" else ("ft" if us else "m")
    paper = a.paper if a.paper != "auto" else ("letter" if us else "a4")
    title = a.title or (route.name if route else "Topographic map %.4f, %.4f" % (clat, clon))
    out = a.output or (re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower() or "map") + "-topo.pdf"
    if not a.plan:
        parent = os.path.dirname(os.path.abspath(out))
        if os.path.isdir(out):
            return fail("--output %s is a folder; give a file name ending in .pdf" % out)
        if not os.path.isdir(parent):
            return fail("the output folder %s does not exist" % parent)
        if not os.access(parent, os.W_OK):
            return fail("cannot write to the output folder %s" % parent)
    opts = render.MapOptions(title=title, subtitle=a.subtitle, units=units, paper=paper, scale=scale,
                             orientation=None if a.orientation == "auto" else a.orientation,
                             grid=a.grid, overlap_mm=a.overlap_mm, max_pages=a.max_pages,
                             contours=not (a.no_contours or a.no_elevation),
                             hillshade=not (a.no_hillshade or a.no_elevation),
                             interval=a.interval, tick_every=a.tick_every, date=a.date)

    if a.plan:
        m = render.TopoMap(opts, route=route, area=area)
        try:
            L = m.prepare()
        except ValueError as e:
            return fail(str(e))
        out = L.describe()
        notes = route_notes + [n for n in m.notes if n not in route_notes]
        out.update({"notes": notes, "units": units, "utm_zone": "%d%s" % (m.zone, "S" if m.south else "N"),
                    "pages": len(L.sheets) + (1 if len(L.sheets) > 1 else 0),
                    "sheets_detail": [{"number": s.number,
                                       "sw_corner": [round(v, 5) for v in m.unproject(s.e0, s.n0)],
                                       "ne_corner": [round(v, 5) for v in m.unproject(s.e1, s.n1)],
                                       "adjacent": s.neighbors} for s in L.sheets]})
        print(json.dumps(out, indent=2))
        return 0

    fetcher = net.CachedFetcher(a.cache_dir, getter=getter, offline=a.offline)
    need_dem = opts.contours or opts.hillshade
    osm_note = []

    def osm_loader(bbox, project, map_scale, areas=None):
        z = 14 if map_scale <= 70000 else 13
        try:  # one label per water name within ~15 cm on paper (lakes are split across many tiles)
            return osm.fetch_features(fetcher, bbox, z, project, name_spacing_m=max(3000.0, map_scale * 0.15),
                                      areas=areas)
        except (net.NetworkError, ValueError) as e:
            osm_note.append(str(e))
            log("warning: OpenStreetMap features skipped: %s" % e)
            return None

    m = render.TopoMap(opts, route=route, area=area, osm_loader=None if a.no_osm else osm_loader, log=log)
    m.notes.extend(route_notes)
    if need_dem:
        m.dem = LazyTerrarium(fetcher, lambda: m.layout.scale)
    try:
        doc = m.build()
    except net.CorruptDataError as e:
        return fail("corrupt data: %s\nThe file was deleted from the cache and downloaded again, and the new copy "
                    "is also unreadable. Try again later; if it persists, run with --clear-cache." % e, 2)
    except net.NetworkError as e:
        if a.offline:
            return fail("elevation tiles for this area are not in the cache (%s): %s\n"
                        "Run once without --offline to download them, or add --no-elevation."
                        % (fetcher.cache_dir, e), 2)
        return fail("could not download elevation tiles: %s\n"
                    "The map needs elevation data from elevation-tiles-prod.s3.amazonaws.com for contours "
                    "and shaded relief. Check the internet connection (or allow that host), then run again; "
                    "tiles already downloaded are cached in %s. To print without contours, add --no-elevation."
                    % (e, fetcher.cache_dir), 2)
    except ValueError as e:
        return fail(str(e))
    if m.feats is None and not a.no_osm:
        m.notes.append("OpenStreetMap features not included: %s" % "; ".join(osm_note or ["unavailable"]))
    data = doc.to_bytes()
    replaced = os.path.exists(out)
    tmp = None
    try:  # write next to the target, then rename: never leaves a half-written PDF behind
        fd, tmp = tempfile.mkstemp(prefix=".topo-", suffix=".pdf.part", dir=os.path.dirname(os.path.abspath(out)))
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, (os.stat(out).st_mode & 0o777) if replaced else (0o666 & ~umask))  # mkstemp makes 0600
        os.replace(tmp, out)
    except OSError as e:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
        return fail("could not write %s: %s" % (out, e))
    if replaced:
        m.notes.append("replaced the existing file %s" % out)
    summary = dict(m.summary)
    summary.update({"output": os.path.abspath(out), "bytes": len(data), "units": units,
                    "contour_interval": getattr(m, "interval", None) if opts.contours else None,
                    "tiles_downloaded": fetcher.downloaded, "tiles_from_cache": fetcher.from_cache,
                    "openstreetmap": m.feats is not None, "notes": list(m.notes),
                    "forced_tick_labels": m.forced_tick_labels})
    if a.json:
        print(json.dumps(summary, indent=2))
    else:
        print("Wrote %s (%d page%s, %s, %s %s)." % (out, summary["pages"], "" if summary["pages"] == 1 else "s",
                                                   summary["scale"], paper, summary["orientation"]))
        if summary.get("contour_interval"):
            print("Contour interval %g %s. UTM zone %s." % (summary["contour_interval"], units, summary["utm_zone"]))
        for n in m.notes:
            print("Note: " + n)
        print("Print at 100% / actual size (turn off fit to page) so the scale bar and grid stay true.")
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
