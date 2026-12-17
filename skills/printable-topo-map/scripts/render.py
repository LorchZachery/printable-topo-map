"""Compose the printable topographic map: frames, raster relief, contours, OSM features,
route overlay, labels, coordinate grid and margin furniture. Produces a pdfgen.Document."""
import datetime
import math

import contours as ct
import geo
import layout as lay
import pdfgen
import terrain
from pdfgen import BOLD, ITALIC, REGULAR, text_width

FT = 0.3048
MILE = 1609.344

# colors
C_CONTOUR = (0.60, 0.36, 0.16)
C_TRACK = (0.86, 0.0, 0.47)
C_WATER = (0.15, 0.45, 0.80)
C_WATER_FILL = (0.70, 0.84, 0.95)
C_WOOD = (0.82, 0.92, 0.76)
C_ICE = (0.86, 0.94, 1.0)
C_ICE_EDGE = (0.35, 0.60, 0.85)
C_GRID = (0.10, 0.10, 0.10)
C_LATLON = (0.15, 0.30, 0.80)
C_PARK = (0.20, 0.55, 0.25)
C_START = (0.0, 0.58, 0.22)
C_FINISH = (0.80, 0.0, 0.0)
WHITE = (1, 1, 1)
BLACK = (0, 0, 0)
HALO = (1.6, WHITE)

NOAA_DECLINATION_URL = "https://www.ngdc.noaa.gov/geomag/calculators/magcalc.shtml"
CREDIT = "Made with printable-topo-map by Lorch Labs"
DISCLAIMER = "Not for navigation without a compass and current map. Map data can be wrong or out of date."


# ---------------------------------------------------------------- label space

class LabelSpace:
    """Oriented-box collision checks for label placement."""

    CELL = 36.0

    def __init__(self, frame):
        self.frame = frame
        self.cells = {}

    @staticmethod
    def box(cx, cy, w, h, angle=0.0, pad=1.0):
        a = math.radians(angle)
        ux, uy = math.cos(a), math.sin(a)
        vx, vy = -uy, ux
        hw, hh = w / 2 + pad, h / 2 + pad
        return [(cx - ux * hw - vx * hh, cy - uy * hw - vy * hh),
                (cx + ux * hw - vx * hh, cy + uy * hw - vy * hh),
                (cx + ux * hw + vx * hh, cy + uy * hw + vy * hh),
                (cx - ux * hw + vx * hh, cy - uy * hw + vy * hh)]

    def _keys(self, poly):
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        c = self.CELL
        for i in range(int(min(xs) // c), int(max(xs) // c) + 1):
            for j in range(int(min(ys) // c), int(max(ys) // c) + 1):
                yield (i, j)

    @staticmethod
    def _overlap(p, q):
        for poly in (p, q):
            for k in range(len(poly)):
                x1, y1 = poly[k]
                x2, y2 = poly[(k + 1) % len(poly)]
                ax, ay = y1 - y2, x2 - x1
                if ax == 0 and ay == 0:
                    continue
                pa = [ax * x + ay * y for x, y in p]
                qa = [ax * x + ay * y for x, y in q]
                if max(pa) < min(qa) or max(qa) < min(pa):
                    return False
        return True

    def inside(self, poly, margin=2.0):
        x0, y0, w, h = self.frame
        return all(x0 + margin <= x <= x0 + w - margin and y0 + margin <= y <= y0 + h - margin
                   for x, y in poly)

    def free(self, poly, need_inside=True):
        if need_inside and not self.inside(poly):
            return False
        seen = set()
        for k in self._keys(poly):
            for i, other in self.cells.get(k, ()):
                if i in seen:
                    continue
                seen.add(i)
                if self._overlap(poly, other):
                    return False
        return True

    def add(self, poly):
        ident = id(poly)
        for k in self._keys(poly):
            self.cells.setdefault(k, []).append((ident, poly))

    def add_polyline(self, pts, half_width=1.5, step=6.0):
        """Mark a line (e.g. the track) as an obstacle."""
        for a, b in zip(pts, pts[1:]):
            d = math.hypot(b[0] - a[0], b[1] - a[1])
            n = max(1, int(d // step))
            ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
            for k in range(n):
                t0, t1 = k / n, (k + 1) / n
                cx = a[0] + (b[0] - a[0]) * (t0 + t1) / 2
                cy = a[1] + (b[1] - a[1]) * (t0 + t1) / 2
                self.add(self.box(cx, cy, d / n, 2 * half_width, ang, pad=0))


def text_box(x, y, s, size, font, angle=0.0, align="center", pad=1.0):
    """Oriented box around text whose baseline starts per align at (x, y)."""
    w = text_width(s, size, font)
    a = math.radians(angle)
    ux, uy = math.cos(a), math.sin(a)
    off = {"left": w / 2, "center": 0.0, "right": -w / 2}[align]
    cx = x + ux * off - uy * (0.28 * size)
    cy = y + uy * off + ux * (0.28 * size)
    return LabelSpace.box(cx, cy, w, 0.95 * size, angle, pad)


# ---------------------------------------------------------------- geometry helpers

def cumulative(pts):
    out = [0.0]
    for a, b in zip(pts, pts[1:]):
        out.append(out[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return out


def point_at(pts, cum, s):
    if s <= 0:
        return pts[0], 0
    for k in range(1, len(pts)):
        if cum[k] >= s:
            seg = cum[k] - cum[k - 1]
            t = 0 if seg == 0 else (s - cum[k - 1]) / seg
            a, b = pts[k - 1], pts[k]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t), k
    return pts[-1], len(pts) - 1


def cut_polyline(pts, gaps):
    """Remove arc-length intervals [(s0, s1), ...] from a polyline."""
    if not gaps:
        return [pts]
    cum = cumulative(pts)
    gaps = sorted(gaps)
    pieces, cur_start = [], 0.0
    for g0, g1 in gaps + [(cum[-1] + 1, cum[-1] + 1)]:
        g0 = max(g0, cur_start)
        if g0 > cur_start:
            seg = _sub(pts, cum, cur_start, min(g0, cum[-1]))
            if len(seg) > 1:
                pieces.append(seg)
        cur_start = max(cur_start, g1)
        if cur_start >= cum[-1]:
            break
    return pieces


def _sub(pts, cum, s0, s1):
    p0, k0 = point_at(pts, cum, s0)
    p1, k1 = point_at(pts, cum, s1)
    return [p0] + [pts[k] for k in range(k0, k1) if s0 < cum[k] < s1] + [p1]


def straight_window(pts, cum, s0, s1, tol):
    """Chord and angle if the polyline between s0 and s1 stays within tol of the chord."""
    if s0 < 0 or s1 > cum[-1]:
        return None
    a, _ = point_at(pts, cum, s0)
    b, _ = point_at(pts, cum, s1)
    dx, dy = b[0] - a[0], b[1] - a[1]
    chord = math.hypot(dx, dy)
    if chord < 0.92 * (s1 - s0) or chord == 0:
        return None
    for k in range(len(pts)):
        if s0 < cum[k] < s1:
            px, py = pts[k]
            if abs((px - a[0]) * dy - (py - a[1]) * dx) / chord > tol:
                return None
    ang = math.degrees(math.atan2(dy, dx))
    if ang > 90:
        ang -= 180
    elif ang < -90:
        ang += 180
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), ang


def bbox_of(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def wrap(text, size, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if text_width(t, size, font) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fmt_int(v):
    return "{:,}".format(int(round(v)))


def scanline_fill(mask, nx, ny, rings):
    """Even-odd fill of rings (grid coords x=col, y=row) into a bytearray mask."""
    edges = []
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if y1 != y2:
                edges.append((x1, y1, x2, y2))
    if not edges:
        return
    ymin = max(0, int(math.ceil(min(min(e[1], e[3]) for e in edges))))
    ymax = min(ny - 1, int(math.floor(max(max(e[1], e[3]) for e in edges))))
    for i in range(ymin, ymax + 1):
        xs = []
        for x1, y1, x2, y2 in edges:
            if (y1 <= i < y2) or (y2 <= i < y1):
                xs.append(x1 + (i - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        base = i * nx
        for a, b in zip(xs[0::2], xs[1::2]):
            j0 = max(0, int(math.ceil(a)))
            j1 = min(nx - 1, int(math.floor(b)))
            for j in range(j0, j1 + 1):
                mask[base + j] = 1


# ---------------------------------------------------------------- the map

class MapOptions:
    def __init__(self, **kw):
        self.title = kw.get("title") or "Topographic map"
        self.units = kw.get("units", "ft")
        self.paper = kw.get("paper", "letter")
        self.scale = kw.get("scale")
        self.orientation = kw.get("orientation")
        self.grid = kw.get("grid", "utm")
        self.overlap_mm = kw.get("overlap_mm", 12.0)
        self.max_pages = kw.get("max_pages", 8)
        self.contours = kw.get("contours", True)
        self.hillshade = kw.get("hillshade", True)
        self.interval = kw.get("interval")
        self.tick_every = kw.get("tick_every")
        self.date = kw.get("date") or datetime.date.today().isoformat()
        self.subtitle = kw.get("subtitle", "")


class TopoMap:
    """Build the whole document. dem: elevation provider or None; osm_loader: callable
    (bbox_latlon, project) -> osm.Features, or None."""

    def __init__(self, opts, route=None, area=None, dem=None, osm_loader=None, log=None):
        self.o = opts
        self.route = route
        self.area = area            # (lat, lon, width_m, height_m) for --center mode
        self.dem = dem
        self.osm_loader = osm_loader
        self.log = log or (lambda msg: None)
        self.notes = []
        self.forced_tick_labels = 0
        self.feats = None
        self.summary = {}

    # -- projection setup
    def _setup(self):
        if self.route:
            pts = self.route.all_points()
        else:
            lat, lon = self.area[0], self.area[1]
            pts = [(lat, lon)]
        lons = [p[1] for p in pts]
        if max(lons) - min(lons) > 180:  # crosses the antimeridian
            lons = [l + 360 if l < 0 else l for l in lons]
        clat = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2
        clon = (min(lons) + max(lons)) / 2
        clon = ((clon + 180) % 360) - 180
        if not -80 <= clat <= 84:
            raise ValueError("UTM maps cover 80S to 84N; this area is at %.1f latitude" % clat)
        self.center = (clat, clon)
        self.zone = geo.utm_zone(clat, clon)
        self.south = clat < 0
        self.gamma = geo.to_utm(clat, clon, self.zone, self.south)[4]

    def project(self, lat, lon):
        e, n = geo.to_utm(lat, lon, self.zone, self.south)[:2]
        return e, n

    def unproject(self, e, n):
        return geo.from_utm(e, n, self.zone, self.south)

    # -- main entry
    def prepare(self):
        """Project the route and choose scale, paper orientation and sheets (no downloads)."""
        self._setup()
        o = self.o
        if self.route:
            self.lines = []
            for ln in self.route.lines:
                self.lines.append({"name": ln["name"], "track": ln.get("track"),
                                   "utm": [self.project(a, b) for a, b in ln["points"]],
                                   "ll": ln["points"]})
            self.wpts = [dict(w, utm=self.project(w["lat"], w["lon"])) for w in self.route.waypoints]
            allpts = [p for ln in self.lines for p in ln["utm"]] + [w["utm"] for w in self.wpts]
            xs, ys = [p[0] for p in allpts], [p[1] for p in allpts]
            bbox = (min(xs), min(ys), max(xs), max(ys))
            if self.lines:
                self.layout = lay.plan(bbox, o.units, o.paper, o.scale, o.orientation,
                                       overlap_mm=o.overlap_mm, max_pages=o.max_pages,
                                       lines=[self._dense_line(ln["utm"]) for ln in self.lines],
                                       wpts=[w["utm"] for w in self.wpts])
            else:  # waypoints only
                self.layout = lay.plan(bbox, o.units, o.paper, o.scale, o.orientation,
                                       overlap_mm=o.overlap_mm, max_pages=o.max_pages,
                                       points=[w["utm"] for w in self.wpts])
            off = [w for w in self.wpts if not any(s.contains(*w["utm"]) for s in self.layout.sheets)]
            self.wpts_off = off
            if off:
                names = []
                for w in off[:8]:
                    d = min(math.hypot(w["utm"][0] - p[0], w["utm"][1] - p[1])
                            for ln in self.lines for p in ln["utm"]) if self.lines else 0
                    names.append("%s (%s from the route)" % (w.get("name") or "unnamed", self.dist_text(d)))
                self.layout.notes.append("%d waypoint%s outside the mapped sheets left off: %s%s" % (
                    len(off), "" if len(off) == 1 else "s", ", ".join(names), ", ..." if len(off) > 8 else ""))
        else:
            self.lines, self.wpts = [], []
            ce, cn = self.project(self.area[0], self.area[1])
            w, h = self.area[2], self.area[3]
            bbox = (ce - w / 2, cn - h / 2, ce + w / 2, cn + h / 2)
            self.layout = lay.plan(bbox, o.units, o.paper, o.scale, o.orientation,
                                   overlap_mm=o.overlap_mm, max_pages=o.max_pages, pad=False)
            self.wpts_off = []
        for n in self.layout.notes:
            if n not in self.notes:
                self.notes.append(n)
        return self.layout

    def build(self):
        o = self.o
        L = self.prepare()
        self.log("Scale 1:{:,}, {} {}, {} sheet(s)".format(L.scale, L.paper, L.orientation, len(L.sheets)))
        self.grids = {}
        if self.osm_loader is not None:  # first: its lakes and sea flatten the elevation grid
            self._load_osm()
        if self.dem is not None and (o.contours or o.hillshade):
            self._load_dem()
        self._route_stats()
        doc = pdfgen.Document(title=o.title, author="printable-topo-map",
                              subject="Topographic map 1:{:,}".format(L.scale),
                              creator="printable-topo-map by Lorch Labs")
        if len(L.sheets) > 1:
            doc.add_page(self._index_page())
        for s in L.sheets:
            doc.add_page(self._sheet_page(s))
        self.summary.update(self.layout.describe())
        self.summary.update({"utm_zone": "%d%s" % (self.zone, "S" if self.south else "N"),
                             "center": [round(self.center[0], 5), round(self.center[1], 5)],
                             "pages": len(doc.pages), "notes": self.notes})
        return doc

    @staticmethod
    def _dense_line(u, step=40.0):
        out = [u[0]]
        for a, b in zip(u, u[1:]):
            d = math.hypot(b[0] - a[0], b[1] - a[1])
            n = max(1, int(d // step))
            for k in range(1, n + 1):
                out.append((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n))
        return out

    # -- data loading
    def _load_dem(self):
        o, L = self.o, self.layout
        res = self.dem.resolution_m(self.center[0])
        step = max(res, L.scale * 0.00022)
        lo, hi, p95 = float("inf"), float("-inf"), 0.0
        masked = {"sea": 0, "void": 0}
        self.dem_bad_sheets = []
        depressions = set()
        for s in L.sheets:
            w, h = s.e1 - s.e0, s.n1 - s.n0
            st = step
            while (w / st + 3) * (h / st + 3) > 900000:
                st *= 1.25
            nx, ny = int(math.ceil(w / st)) + 3, int(math.ceil(h / st)) + 3
            ew, nn = s.e0 - st, s.n1 + st
            self.log("Elevation grid %dx%d at %.1f m for sheet %d" % (nx, ny, st, s.number))
            rows = self.dem.grid(self.zone, self.south, ew, nn, st, nx, ny)
            bad, total = getattr(self.dem, "last_seams", (0, 0))
            if bad >= 2 and bad >= 0.25 * total:
                # tiles that do not match their neighbours: contours would draw walls along tile edges
                self.dem_bad_sheets.append(s.number)
                continue
            floor, names = terrain.depression_floor(self.sheet_bbox_ll(s))
            depressions.update(names)
            rows, cnt = terrain.clean_elevations(rows, st, floor)
            masked["sea"] += cnt["sea"]
            masked["void"] += cnt["void"]
            masked["water"] = masked.get("water", 0) + self._flatten_water(rows, ew, nn, st, nx, ny)
            smooth_rows = terrain.smooth(rows, 1)
            a, b, p = terrain.slope_stats(smooth_rows, st)
            lo, hi, p95 = min(lo, a), max(hi, b), max(p95, p)
            self.grids[s.number] = {"rows": rows, "smooth": smooth_rows, "step": st, "ew": ew, "nn": nn,
                                    "nx": nx, "ny": ny}
        self.masked = masked
        if self.dem_bad_sheets:
            which = ("this map" if len(self.dem_bad_sheets) == len(L.sheets) else
                     "sheet%s %s" % ("" if len(self.dem_bad_sheets) == 1 else "s",
                                     ", ".join(str(k) for k in self.dem_bad_sheets)))
            self.notes.append(
                "the elevation data for %s is defective (tiles that do not match their neighbours, a known "
                "problem of the source data in places such as near 180 degrees longitude in Fiji); contours, "
                "shaded relief and climb figures were left out there rather than drawn wrong" % which)
        if getattr(self.dem, "seams_repaired", 0):
            self.notes.append("straight lines of bad elevation data where two source datasets meet were "
                              "smoothed in %d elevation tile(s)" % self.dem.seams_repaired)
        if masked["void"]:
            self.notes.append("%s elevation cells with missing or bad data (pits or blocks far below or above "
                              "their surroundings) were filled from the surrounding terrain" % fmt_int(masked["void"]))
        if masked["sea"]:
            kept = ("; land below sea level in %s is kept" % ", ".join(sorted(depressions))) if depressions else ""
            self.notes.append("depths below sea level in the elevation data (sea floor, sea lochs, tidal "
                              "rivers) are shown at sea level, with no contours below 0 m%s" % kept)
        if not self.grids:
            self.relief = None
            self.interval, self.index_every = (o.interval or 0), 5
            return
        self.relief = (lo, hi)
        self.summary["relief_m"] = [round(lo), round(hi)]
        if o.interval:
            self.interval, self.index_every = o.interval, (4 if o.interval in (25, 250) else 5)
        else:
            self.interval, self.index_every = ct.choose_interval(L.scale, o.units, hi - lo, p95)
        f = 3.28084 if o.units == "ft" else 1.0
        self.log("Relief %s\u2013%s %s (land%s), steep slope (95th pct) %.2f, contour interval %s %s"
                 % (fmt_int(lo * f), fmt_int(hi * f), o.units,
                    "; sea floor masked" if masked["sea"] else "", p95, self.interval, o.units))

    FLAT_WATER = ("ocean", "lake", "pond", "dock")

    def _flatten_water(self, rows, ew, nn, st, nx, ny):
        """Set each mapped sea or lake area (OpenStreetMap) to the median elevation inside it, so
        noise and artifacts in the elevation data over water (sea-surface blobs in Svalbard's
        ArcticDEM, for example) draw no contours. Rivers are left alone: they slope. Returns the
        number of cells changed."""
        f = self.feats
        if f is None or not f.water:
            return 0
        classes = getattr(f, "water_class", None) or [""] * len(f.water)
        mask = bytearray(nx * ny)
        for rings, cls in zip(f.water, classes):
            if cls not in self.FLAT_WATER:
                continue
            gr = [[((e - ew) / st, (nn - n) / st) for e, n in r] for r in rings if len(r) > 2]
            if not gr:
                continue
            xs = [p[0] for r in gr for p in r]
            ys = [p[1] for r in gr for p in r]
            if max(xs) < 0 or min(xs) > nx or max(ys) < 0 or min(ys) > ny:
                continue
            scanline_fill(mask, nx, ny, gr)
        changed = 0
        seen = bytearray(nx * ny)
        for k0 in range(nx * ny):
            if not mask[k0] or seen[k0]:
                continue
            comp, stack = [], [k0]
            seen[k0] = 1
            while stack:
                k = stack.pop()
                comp.append(k)
                i, j = divmod(k, nx)
                for nb in ((k - 1) if j > 0 else -1, (k + 1) if j < nx - 1 else -1,
                           (k - nx) if i > 0 else -1, (k + nx) if i < ny - 1 else -1):
                    if nb >= 0 and mask[nb] and not seen[nb]:
                        seen[nb] = 1
                        stack.append(nb)
            vals = sorted(rows[k // nx][k % nx] for k in comp)
            level = vals[len(vals) // 2]
            for k in comp:
                rows[k // nx][k % nx] = level
            changed += len(comp)
        return changed

    def grid_value(self, e, n):
        """Elevation (m) from the cleaned sheet grids at UTM (e, n), or None outside them."""
        for g in self.grids.values():
            x = (e - g["ew"]) / g["step"]
            y = (g["nn"] - n) / g["step"]
            if 0 <= x <= g["nx"] - 1 and 0 <= y <= g["ny"] - 1:
                j, i = min(int(x), g["nx"] - 2), min(int(y), g["ny"] - 2)
                fx, fy = x - j, y - i
                r0, r1 = g["rows"][i], g["rows"][i + 1]
                top = r0[j] + (r0[j + 1] - r0[j]) * fx
                bot = r1[j] + (r1[j + 1] - r1[j]) * fx
                return top + (bot - top) * fy
        return None

    def _load_osm(self):
        """OpenStreetMap features for each sheet's own area (not the bounding box of all sheets),
        so long multi-sheet routes keep trails and names; sheets past the tile cap are listed."""
        m = 0.002
        areas = []
        for s in self.layout.sheets:
            so, we, no, ea = self.sheet_bbox_ll(s)
            areas.append((so - m, we - m, no + m, ea + m))
        bbox = (min(a[0] for a in areas), min(a[1] for a in areas), max(a[2] for a in areas),
                max(a[3] for a in areas))
        self.feats = self.osm_loader(bbox, self.project, self.layout.scale, areas)
        self.osm_missing = []
        if self.feats is not None and getattr(self.feats, "skipped", None):
            self.osm_missing = [self.layout.sheets[i].number for i in self.feats.skipped]
            self.notes.append("OpenStreetMap trails, roads, water and names are missing on sheet%s %s: the job "
                              "reached the limit of %d map tiles. Make a separate map for that part of the route "
                              "to get them." % ("" if len(self.osm_missing) == 1 else "s",
                                                _num_ranges(self.osm_missing), osm_tile_cap()))

    def _route_stats(self):
        self.ticks = []
        if not self.lines:
            return
        unit = MILE if self.o.units == "ft" else 1000.0
        groups = []
        for ln in self.lines:
            if groups and groups[-1][0] == ln["track"] and ln["track"] is not None:
                groups[-1][1].append(ln)
            else:
                groups.append((ln["track"], [ln]))
        total = 0.0
        for _, lns in groups:
            for ln in lns:
                ll = ln["ll"]
                total += sum(geo.haversine_m(a[0], a[1], b[0], b[1]) for a, b in zip(ll, ll[1:]))
        every = self.o.tick_every
        if not every:
            tu = total / unit
            every = 0.5 if tu < 3 else (1 if tu <= 30 else (2 if tu <= 60 else 5))
        self.tick_every = every
        # ticks: walk each group along its UTM line (projected distances, tiny scale error)
        for _, lns in groups:
            dist, nxt = 0.0, every * unit
            for ln in lns:
                ll, u = ln["ll"], ln["utm"]
                for k in range(1, len(u)):
                    d = geo.haversine_m(ll[k - 1][0], ll[k - 1][1], ll[k][0], ll[k][1])
                    while d > 0 and dist + d >= nxt:
                        t = (nxt - dist) / d
                        a, b = u[k - 1], u[k]
                        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                        self.ticks.append((nxt / unit, p, math.atan2(b[1] - a[1], b[0] - a[0])))
                        nxt += every * unit
                    dist += d
        st = {"distance_m": round(total, 1)}
        if self.dem is not None and not getattr(self, "dem_bad_sheets", None):
            try:
                prof = self._profile()
                if prof:
                    gain = loss = 0.0
                    ref = prof[0]
                    for z in prof[1:]:
                        if z - ref >= 3:
                            gain += z - ref
                            ref = z
                        elif ref - z >= 3:
                            loss += ref - z
                            ref = z
                    st.update({"gain_m": round(gain), "loss_m": round(loss),
                               "high_m": round(max(prof)), "low_m": round(min(prof))})
            except Exception as e:  # stats are a nicety; never fail the map for them
                self.notes.append("route elevation stats skipped: %s" % e)
        self.route_stats = st
        self.summary["route"] = st

    def _profile(self, step=20.0):
        """Elevations every ~step m along the lines, from the cleaned sheet grids (sea and voids
        masked). Interpolates on the UTM plane, so lines across 180 degrees stay short."""
        pts = []
        for ln in self.lines:
            u = ln["utm"]
            pts.append(u[0])
            for a, b in zip(u, u[1:]):
                d = math.hypot(b[0] - a[0], b[1] - a[1])
                n = max(1, int(d // step))
                for k in range(1, n + 1):
                    pts.append((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n))
        out, missing = [], []
        for k, (e, n) in enumerate(pts):
            v = self.grid_value(e, n) if self.grids else None
            out.append(v)
            if v is None:
                missing.append(k)
        if missing:  # outside every sheet grid: read the tiles, keep sea floor at sea level
            vals = self.dem.sample_points([self.unproject(*pts[k]) for k in missing])
            for k, v in zip(missing, vals):
                out[k] = max(v, 0.0)
        return out

    # -- formatting
    def elev_text(self, meters):
        v = meters / FT if self.o.units == "ft" else meters
        return "%d" % int(round(v))

    def dist_text(self, meters):
        if self.o.units == "ft":
            if meters < 0.1 * MILE:  # "0.0 mi" says nothing; short distances in feet
                return "%s ft" % fmt_int(meters / FT)
            return "%.1f mi" % (meters / MILE)
        if meters < 100:
            return "%d m" % int(round(meters))
        return "%.1f km" % (meters / 1000)

    # ------------------------------------------------------------ sheet page
    def _sheet_page(self, sheet):
        o, L = self.o, self.layout
        pw, ph = lay.page_size(L.paper, L.orientation)
        fx, fy, fw, fh = lay.frame_box(L.paper, L.orientation)
        c = pdfgen.Canvas(pw, ph)
        k = lay.PT_PER_M / L.scale

        def P(e, n):
            return (fx + (e - sheet.e0) * k, fy + (n - sheet.n0) * k)

        def Pl(pts):
            return [P(e, n) for e, n in pts]

        frame = (fx, fy, fw, fh)
        space = LabelSpace(frame)
        sb = (sheet.e0, sheet.n0, sheet.e1, sheet.n1)

        def visible(pts, margin=50.0):
            x0, y0, x1, y1 = bbox_of(pts)
            return not (x1 < sb[0] - margin or x0 > sb[2] + margin or y1 < sb[1] - margin or y0 > sb[3] + margin)

        c.save()
        c.clip_rect(fx, fy, fw, fh)
        g = self.grids.get(sheet.number)
        # 1. background raster: hillshade x landcover tint, water fill
        if g is not None and o.hillshade:
            self._draw_raster(c, g, P, k)
        elif self.feats is not None:
            self._draw_vector_fills(c, Pl, visible)
        # 2. contours (computed now, drawn after labels are placed)
        contour_lines = self._contours(g, P) if (g is not None and o.contours) else []
        # 3. track obstacle + fixed route symbols reserve space first
        track_page = [Pl(ln["utm"]) for ln in self.lines]
        for t in track_page:
            space.add_polyline(t, half_width=2.5)
        self._peak_syms = self._reserve_peaks(space, P) if self.feats is not None else {}
        route_labels = self._place_route_labels(space, P, sheet)
        osm_labels = self._place_osm_labels(space, Pl, P, visible) if self.feats is not None else []
        contour_labels, gaps = self._place_contour_labels(space, contour_lines)
        # draw contours with gaps
        c.line_cap(1)
        c.line_join(1)
        c.stroke_color(*C_CONTOUR)
        for idx_flag, width in ((False, 0.3), (True, 0.7)):
            c.line_width(width)
            for ci, (lvl, is_index, pts) in enumerate(contour_lines):
                if is_index != idx_flag:
                    continue
                for piece in cut_polyline(pts, gaps.get(ci, [])):
                    c.polyline(piece)
                    c.stroke()
        # OSM lines
        if self.feats is not None:
            self._draw_osm_lines(c, Pl, visible, g)
        # grids
        if o.grid in ("utm", "both"):
            self._draw_utm_grid(c, sheet, P, frame)
        if o.grid in ("latlon", "both"):
            self._draw_latlon_grid(c, sheet, P, frame)
        # track
        for t in track_page:
            c.line_cap(1)
            c.line_join(1)
            c.dash()
            c.stroke_color(*WHITE)
            c.line_width(3.4)
            c.polyline(t)
            c.stroke()
            c.stroke_color(*C_TRACK)
            c.line_width(1.7)
            c.polyline(t)
            c.stroke()
        # labels and symbols on top
        for lbl in contour_labels:
            c.text(*lbl[:3], size=lbl[3], font=lbl[4], angle=lbl[5], align="center", color=C_CONTOUR)
        for draw in osm_labels:
            draw(c)
        for draw in route_labels:
            draw(c)
        c.restore()
        # neatline
        c.stroke_color(*BLACK)
        c.line_width(0.8)
        c.dash()
        c.rect(fx, fy, fw, fh)
        c.stroke()
        if o.grid in ("utm", "both"):
            self._utm_grid_labels(c, sheet, P, frame)
        self._panel(c, sheet, frame)
        return c

    # -- raster background
    def _draw_raster(self, c, g, P, k):
        nx, ny, st = g["nx"], g["ny"], g["step"]
        img = bytearray(terrain.hillshade(g["rows"], st))
        if self.feats is not None:
            ew, nn = g["ew"], g["nn"]

            def to_grid(ring):
                return [((e - ew) / st, (nn - n) / st) for e, n in ring]

            for polys, color, mode in ((self.feats.wood, C_WOOD, "mul"), (self.feats.ice, C_ICE, "mul"),
                                       (self.feats.water, C_WATER_FILL, "set")):
                if not polys:
                    continue
                mask = bytearray(nx * ny)
                for rings in polys:
                    gr = [to_grid(r) for r in rings if len(r) > 2]
                    if gr:
                        xs = [p[0] for r in gr for p in r]
                        ys = [p[1] for r in gr for p in r]
                        if max(xs) < 0 or min(xs) > nx or max(ys) < 0 or min(ys) > ny:
                            continue
                        scanline_fill(mask, nx, ny, gr)
                if mode == "set":
                    g["water_mask"] = mask
                r, gg, b = (int(255 * v) for v in color)
                for idx in range(nx * ny):
                    if mask[idx]:
                        q = idx * 3
                        if mode == "mul":
                            img[q] = img[q] * r // 255
                            img[q + 1] = img[q + 1] * gg // 255
                            img[q + 2] = img[q + 2] * b // 255
                        else:
                            img[q], img[q + 1], img[q + 2] = r, gg, b
        x0, y1 = P(g["ew"] - st / 2, g["nn"] + st / 2)
        c.image("Relief", pdfgen.Image(nx, ny, bytes(img), 3), x0, y1 - ny * st * k, nx * st * k, ny * st * k)

    def _draw_vector_fills(self, c, Pl, visible):
        for polys, color in ((self.feats.wood, C_WOOD), (self.feats.ice, C_ICE), (self.feats.water, C_WATER_FILL)):
            c.fill_color(*color)
            for rings in polys:
                rr = [r for r in rings if len(r) > 2]
                if rr and visible(rr[0]):
                    for r in rr:
                        c.polyline(Pl(r), close=True)
                    c.fill(even_odd=True)

    # -- contours
    def _contours(self, g, P):
        rows, st = g["smooth"], g["step"]
        to_m = FT if self.o.units == "ft" else 1.0
        lo = min(min(r) for r in rows)
        hi = max(max(r) for r in rows)
        lv_units = ct.levels(lo / to_m, hi / to_m, self.interval)
        lv_m = [v * to_m for v in lv_units]
        res = ct.marching_squares(rows, lv_m)
        ew, nn = g["ew"], g["nn"]
        out = []
        idx_iv = self.interval * self.index_every
        for v_u, v_m in zip(lv_units, lv_m):
            is_index = abs(round(v_u / idx_iv) * idx_iv - v_u) < 1e-6
            for line in res.get(v_m, []):
                pts = [P(ew + x * st, nn - y * st) for x, y in line]
                pts = ct.simplify(pts, 0.25)
                if len(pts) > 1 and ct.polyline_length(pts) > 3:
                    out.append((v_u, is_index, pts))
        return out

    def _place_contour_labels(self, space, contour_lines):
        labels, gaps = [], {}
        size = 5.6
        for ci, (lvl, is_index, pts) in enumerate(contour_lines):
            if not is_index:
                continue
            cum = cumulative(pts)
            if cum[-1] < 60:
                continue
            s_txt = "%d" % int(round(lvl))
            w = text_width(s_txt, size, REGULAR)
            pos = 45.0
            while pos < cum[-1] - 20:
                win = straight_window(pts, cum, pos - w / 2 - 2, pos + w / 2 + 2, 1.2)
                if win:
                    (mx, my), ang = win
                    box = LabelSpace.box(mx, my, w + 2, size, ang, pad=1.5)
                    if space.free(box):
                        space.add(box)
                        a = math.radians(ang)
                        bx, by = mx + math.sin(a) * size * 0.35, my - math.cos(a) * size * 0.35
                        labels.append((bx, by, s_txt, size, REGULAR, ang))
                        gaps.setdefault(ci, []).append((pos - w / 2 - 2.2, pos + w / 2 + 2.2))
                        pos += 260.0
                        continue
                pos += 18.0
        return labels, gaps

    # -- OSM drawing
    @staticmethod
    def _outside_water(pts, g):
        """Pieces of a waterway line (UTM) that are not inside mapped water areas (lakes, river
        areas), using the sheet's water raster; the whole line when there is none."""
        mask = g.get("water_mask") if g else None
        if mask is None:
            return [pts]
        nx, ny, st, ew, nn = g["nx"], g["ny"], g["step"], g["ew"], g["nn"]
        pieces, cur = [], [pts[0]]
        for a, b in zip(pts, pts[1:]):
            j = int(round(((a[0] + b[0]) / 2 - ew) / st))
            i = int(round((nn - (a[1] + b[1]) / 2) / st))
            wet = 0 <= i < ny and 0 <= j < nx and mask[i * nx + j]
            if wet:
                if len(cur) > 1:
                    pieces.append(cur)
                cur = [b]
            else:
                cur.append(b)
        if len(cur) > 1:
            pieces.append(cur)
        return pieces

    def _draw_osm_lines(self, c, Pl, visible, g=None):
        f = self.feats
        c.line_cap(1)
        c.line_join(1)
        # water outlines
        c.stroke_color(*C_WATER)
        c.line_width(0.4)
        c.dash()
        for pts in f.water_edges:
            if len(pts) > 1 and visible(pts):
                c.polyline(ct.simplify(Pl(pts), 0.2))
                c.stroke()
        for cls, inter, pts in f.waterways:
            if len(pts) < 2 or not visible(pts):
                continue
            c.line_width(0.9 if cls in ("river", "canal") else 0.5)
            c.dash((3, 1, 0.6, 1) if inter else ())
            for piece in self._outside_water(pts, g):  # no centerlines drawn across lakes
                c.polyline(ct.simplify(Pl(piece), 0.2))
                c.stroke()
        # park / wilderness boundaries
        c.stroke_color(*C_PARK)
        c.line_width(0.8)
        c.dash((5, 2))
        for cls, name, pts in f.parks:
            if len(pts) > 1 and visible(pts):
                c.polyline(ct.simplify(Pl(pts), 0.3))
                c.stroke()
        c.dash()
        # roads: casings then fills for major, then minor, tracks, paths
        major = [(Pl(p), b) for cls, sub, b, p in f.roads if cls in osm_major() and visible(p)]
        c.stroke_color(0.25, 0.25, 0.25)
        c.line_width(2.4)
        for pts, b in major:
            c.dash((2, 1.5) if b == "tunnel" else ())
            c.polyline(pts)
            c.stroke()
        c.dash()
        c.stroke_color(1, 0.93, 0.70)
        c.line_width(1.3)
        for pts, b in major:
            c.polyline(pts)
            c.stroke()
        c.stroke_color(0.15, 0.15, 0.15)
        for cls, sub, b, p in f.roads:
            if cls in osm_major() or len(p) < 2 or not visible(p):
                continue
            pts = ct.simplify(Pl(p), 0.2)
            if cls == "path":
                c.line_width(0.6)
                c.dash((2.2, 1.3))
            elif cls == "track":
                c.line_width(0.75)
                c.dash((4, 1.5))
            else:
                c.line_width(0.9)
                c.dash()
            c.polyline(pts)
            c.stroke()
        c.dash()

    def _place_osm_labels(self, space, Pl, P, visible):
        f = self.feats
        draws = []
        # peaks
        for name, ele, cls, pt in sorted(f.peaks, key=lambda p: -(p[1] or 0)):
            x, y = P(*pt)
            if not space.inside([(x, y)], 3):
                continue
            if cls in ("peak", "volcano", "hill"):
                tri = [(x - 2.6, y - 1.6), (x + 2.6, y - 1.6), (x, y + 2.8)]
                lines = [(name, 6.0, BOLD)] if name else []
                if ele is not None:
                    lines.append((self.elev_text(ele), 5.5, REGULAR))
                # the triangle itself was reserved by _reserve_peaks; labels sit just clear of it
                placed = self._place_block(space, x, y, lines, None, offset=5.0) if lines else None
                if placed is None and name and ele is not None:  # fallback: elevation only
                    placed = self._place_block(space, x, y, lines[1:], None, offset=5.0)
                if placed is None:
                    placed = []  # the summit symbol is always drawn, even without a label

                def d(c, tri=tri, placed=placed):
                    c.fill_color(0.15, 0.1, 0.05)
                    c.polyline(tri, close=True)
                    c.fill()
                    for args in placed:
                        c.text(*args[:3], size=args[3], font=args[4], align=args[5], halo=HALO)
                draws.append(d)
            elif name and cls in ("saddle",):
                box = text_box(x, y - 2, name, 5.5, ITALIC)
                if space.free(box):
                    space.add(box)
                    draws.append(lambda c, x=x, y=y, name=name: c.text(x, y - 2, name, 5.5, ITALIC,
                                                                       align="center", halo=HALO))
        for name, cls, pt in f.places:
            x, y = P(*pt)
            size = 8.0 if cls in ("city", "town") else 6.5
            box = text_box(x, y - size * 0.3, name, size, REGULAR)
            if space.free(box):
                space.add(box)
                draws.append(lambda c, x=x, y=y, name=name, size=size: c.text(
                    x, y - size * 0.3, name, size, REGULAR, align="center", halo=HALO))
        for name, cls, pt in f.water_names:
            x, y = P(*pt)
            box = text_box(x, y - 2, name, 6.0, ITALIC)
            if space.free(box):
                space.add(box)
                draws.append(lambda c, x=x, y=y, name=name: c.text(x, y - 2, name, 6.0, ITALIC, align="center",
                                                                   halo=HALO, color=C_WATER))
        draws += self._line_labels(space, Pl, visible, f.road_names, 5.6, REGULAR, BLACK)
        draws += self._line_labels(space, Pl, visible, f.waterway_names, 5.6, ITALIC, C_WATER)
        return draws

    def _line_labels(self, space, Pl, visible, items, size, font, color):
        draws = []
        placed_at = {}
        # longest pieces first so each name lands on its best stretch
        cand = []
        for name, cls, pts in items:
            if len(pts) > 1 and visible(pts):
                pp = ct.simplify(Pl(pts), 0.3)
                cand.append((ct.polyline_length(pp), name, pp))
        cand.sort(key=lambda t: -t[0])
        for length, name, pts in cand:
            w = text_width(name, size, font)
            if length < w + 10:
                continue
            cum = cumulative(pts)
            s = cum[-1] / 2
            done = False
            for off in (0, 0.15, -0.15, 0.3, -0.3, 0.4, -0.4):
                pos = s + off * cum[-1]
                win = straight_window(pts, cum, pos - w / 2 - 1, pos + w / 2 + 1, 1.6)
                if not win:
                    continue
                (mx, my), ang = win
                if any(math.hypot(mx - px, my - py) < 220 for px, py in placed_at.get(name, [])):
                    break
                a = math.radians(ang)
                nxo, nyo = -math.sin(a), math.cos(a)
                # beside the line, not on it
                bx, by = mx + nxo * 2.0, my + nyo * 2.0
                box = text_box(bx, by, name, size, font, ang)
                if space.free(box):
                    space.add(box)
                    placed_at.setdefault(name, []).append((mx, my))
                    draws.append(lambda c, bx=bx, by=by, name=name, ang=ang: c.text(
                        bx, by, name, size, font, angle=ang, align="center", halo=HALO, color=color))
                    done = True
                    break
            if done:
                continue
        return draws

    def _reserve_peaks(self, space, P):
        """Reserve every summit triangle before any label is placed, so no label covers one."""
        syms = {}
        for name, ele, cls, pt in self.feats.peaks:
            if cls not in ("peak", "volcano", "hill"):
                continue
            x, y = P(*pt)
            if space.inside([(x, y)], 3):
                box = LabelSpace.box(x, y + 0.6, 5.2, 4.4, 0, 0.3)
                space.add(box)
                syms[(round(x, 1), round(y, 1))] = box
        return syms

    def _place_block(self, space, x, y, lines, symbol_box, offset=4.0):
        """Place a multi-line label block around a point; returns text draw args or None."""
        heights = [sz * 1.1 for _, sz, _ in lines]
        width = max(text_width(t, sz, f) for t, sz, f in lines)
        total = sum(heights)
        cands = [("right", x + offset, y + total / 2 - heights[0] * 0.75),
                 ("left", x - offset, y + total / 2 - heights[0] * 0.75),
                 ("center", x, y + offset + total - heights[0] * 0.8),
                 ("center", x, y - offset - heights[0] * 0.75)]
        for align, ax, ay in cands:
            args, boxes, yy = [], [], ay
            for (t, sz, f), hgt in zip(lines, heights):
                args.append((ax, yy, t, sz, f, align))
                boxes.append(text_box(ax, yy, t, sz, f, 0, align, pad=1.0))
                yy -= hgt
            if all(space.free(b) for b in boxes):
                for b in boxes:
                    space.add(b)
                if symbol_box is not None:
                    space.add(symbol_box)
                return args
        return None

    # -- route symbols and labels
    def _place_route_labels(self, space, P, sheet):
        draws = []
        if not self.lines and not self.wpts:
            return draws
        first = self.lines[0]["utm"] if self.lines else None
        last = self.lines[-1]["utm"] if self.lines else None
        same = first is not None and math.hypot(first[0][0] - last[-1][0], first[0][1] - last[-1][1]) < 60
        markers = []
        if first:
            markers.append(("start", first[0], "Start/Finish" if same else "Start"))
            if not same:
                markers.append(("finish", last[-1], "Finish"))
        wpts = []
        for w in self.wpts:
            near = None
            for m in markers:
                if math.hypot(w["utm"][0] - m[1][0], w["utm"][1] - m[1][1]) < 40:
                    near = m
            if near is not None and w.get("name"):
                idx = markers.index(near)
                markers[idx] = (near[0], near[1], "%s (%s)" % (w["name"], near[2].lower()))
            else:
                wpts.append(w)
        if self.feats is not None:  # a waypoint on a mapped summit: the summit label says it already
            keep = []
            for w in wpts:
                nm = (w.get("name") or "").lower()
                dup = any(pn and math.hypot(w["utm"][0] - pt[0], w["utm"][1] - pt[1]) < 150
                          and (pn.lower() in nm or nm in pn.lower())
                          for pn, ele, cls, pt in self.feats.peaks)
                if not dup:
                    keep.append(w)
            wpts = keep
        self._wpts_drawn = bool(wpts)
        # reserve symbols first
        syms = []
        for kind, pt, label in markers:
            x, y = P(*pt)
            if not space.inside([(x, y)], 0):  # off this sheet: no symbol and no stray label
                continue
            space.add(LabelSpace.box(x, y, 11, 11, 0, 0.5))
            syms.append((kind, x, y, label))
        for w in wpts:
            x, y = P(*w["utm"])
            if not space.inside([(x, y)], 0):
                continue
            space.add(LabelSpace.box(x, y, 5, 5, 0, 0.5))
            syms.append(("wpt", x, y, w.get("name", "")))
        for kind, x, y, label in syms:
            size = 6.5 if kind != "wpt" else 6.0
            font = BOLD if kind != "wpt" else REGULAR
            spot = None
            for r in (7, 11, 16):
                for dx, dy, al in ((r, -2.2, "left"), (-r, -2.2, "right"), (0, r - 1, "center"),
                                   (0, -r - 4.5, "center"), (r, r - 3, "left"), (-r, r - 3, "right"),
                                   (r, -r - 2, "left"), (-r, -r - 2, "right")):
                    box = text_box(x + dx, y + dy, label, size, font, 0, al)
                    if space.free(box, need_inside=False) and space.inside(box, 1):
                        space.add(box)
                        spot = (x + dx, y + dy, al)
                        break
                if spot:
                    break

            def d(c, kind=kind, x=x, y=y, label=label, spot=spot, size=size, font=font):
                c.dash()
                if kind == "wpt":
                    c.fill_color(0.1, 0.1, 0.1)
                    c.stroke_color(*WHITE)
                    c.line_width(0.8)
                    c.circle(x, y, 2.3)
                    c.fill_stroke()
                elif kind == "start":
                    c.fill_color(*C_START)
                    c.stroke_color(*WHITE)
                    c.line_width(1.0)
                    c.circle(x, y, 3.8)
                    c.fill_stroke()
                    if "finish" in label.lower():
                        c.stroke_color(*C_FINISH)
                        c.line_width(1.2)
                        c.circle(x, y, 5.4)
                        c.stroke()
                else:
                    c.fill_color(*C_FINISH)
                    c.stroke_color(*WHITE)
                    c.line_width(1.0)
                    c.rect(x - 3.4, y - 3.4, 6.8, 6.8)
                    c.fill_stroke()
                if spot and label:
                    c.text(spot[0], spot[1], label, size, font, align=spot[2], halo=HALO)
            draws.append(d)
        # distance ticks: merge ticks that land on the same spot (out-and-back), skip ones on the end markers
        groups = []
        for value, pt, heading in self.ticks:
            x, y = P(*pt)
            if not space.inside([(x, y)], 5):  # at or past the sheet edge: the neighbouring sheet shows it
                continue
            if any(math.hypot(x - sx, y - sy) < 9 for kind, sx, sy, _ in syms if kind != "wpt"):
                continue
            for gp in groups:
                if math.hypot(gp["x"] - x, gp["y"] - y) < 14:
                    gp["values"].append(value)
                    break
            else:
                groups.append({"x": x, "y": y, "h": heading, "values": [value]})
        tick_draws = []
        for gp in groups:
            x, y, h = gp["x"], gp["y"], gp["h"]
            nxp, nyp = -math.sin(h), math.cos(h)
            txt = ", ".join(("%g" % round(v, 2)) for v in gp["values"])
            tick = [(x - nxp * 3.2, y - nyp * 3.2), (x + nxp * 3.2, y + nyp * 3.2)]
            placed = None
            ux, uy = math.cos(h), math.sin(h)
            dirs = [(nxp, nyp), (-nxp, -nyp)]
            for a, b in ((1, 1), (1, -1), (-1, 1), (-1, -1)):  # diagonals, then along the track
                dirs.append(((nxp * a + ux * b) * 0.7071, (nyp * a + uy * b) * 0.7071))
            dirs += [(ux, uy), (-ux, -uy)]
            for dist in (7.5, 11, 15, 20, 26):
                for dx, dy in dirs:
                    lx, ly = x + dx * dist, y + dy * dist - 2.2
                    box = text_box(lx, ly, txt, 6.0, BOLD)
                    if space.free(box):
                        placed = (lx, ly)
                        space.add(box)
                        break
                if placed:
                    break
            if placed is None:  # crowded: draw it anyway (white halo keeps it readable) rather than drop it
                for dx, dy in dirs:
                    lx, ly = x + dx * 7.5, y + dy * 7.5 - 2.2
                    if space.inside(text_box(lx, ly, txt, 6.0, BOLD), 0):
                        break
                placed = (lx, ly)
                self.forced_tick_labels += 1
            tick_draws.append((tick, txt, placed))

        def draw_ticks(c):
            for tick, txt, placed in tick_draws:
                c.dash()
                c.stroke_color(*WHITE)
                c.line_width(2.6)
                c.line_cap(1)
                c.polyline(tick)
                c.stroke()
                c.stroke_color(0.1, 0.1, 0.1)
                c.line_width(1.1)
                c.polyline(tick)
                c.stroke()
                if placed:
                    c.text(placed[0], placed[1], txt, 6.0, BOLD, align="center", halo=HALO)
        draws.insert(0, draw_ticks)
        return draws

    # -- grids
    def grid_spacing(self):
        return 1000.0 if self.layout.scale <= 70000 else 2000.0

    def _draw_utm_grid(self, c, sheet, P, frame):
        sp = self.grid_spacing()
        c.stroke_color(*C_GRID)
        c.line_width(0.3)
        c.dash()
        fx, fy, fw, fh = frame
        e = math.ceil(sheet.e0 / sp) * sp
        while e <= sheet.e1:
            x = P(e, sheet.n0)[0]
            if fx + 1.5 < x < fx + fw - 1.5:  # a line hugging the neatline reads as a double border
                c.polyline([P(e, sheet.n0), P(e, sheet.n1)])
                c.stroke()
            e += sp
        n = math.ceil(sheet.n0 / sp) * sp
        while n <= sheet.n1:
            y = P(sheet.e0, n)[1]
            if fy + 1.5 < y < fy + fh - 1.5:
                c.polyline([P(sheet.e0, n), P(sheet.e1, n)])
                c.stroke()
            n += sp

    def _utm_grid_labels(self, c, sheet, P, frame):
        fx, fy, fw, fh = frame
        sp = self.grid_spacing()

        def parts(v, suffix, first):
            km = int(round(v / 1000))
            s = str(km)
            big = s[-2:]
            small = s[:-2]
            return [(small, 5.0, REGULAR), (big, 7.5, BOLD)] + ([("000m" + suffix, 5.0, REGULAR)] if first else [])

        def draw_parts(x, y, segs, angle=0.0):
            total = sum(text_width(t, s, f) for t, s, f in segs if t)
            a = math.radians(angle)
            ux, uy = math.cos(a), math.sin(a)
            pos = -total / 2
            for t, s, f in segs:
                if not t:
                    continue
                w = text_width(t, s, f)
                raise_ = 2.0 if s < 6 and t[0].isdigit() and "m" not in t else 0.0
                c.text(x + ux * pos - uy * raise_, y + uy * pos + ux * raise_, t, s, f, angle=angle)
                pos += w

        e = math.ceil(sheet.e0 / sp) * sp
        first = True
        while e <= sheet.e1:
            x, _ = P(e, sheet.n0)
            if fx + 14 < x < fx + fw - 14:
                segs = parts(e, "E", first)
                draw_parts(x, fy + fh + 3.5, segs)
                draw_parts(x, fy - 9.5, segs)
                first = False
            e += sp
        n = math.ceil(sheet.n0 / sp) * sp
        first = True
        while n <= sheet.n1:
            _, y = P(sheet.e0, n)
            if fy + 14 < y < fy + fh - 14:
                segs = parts(n, "N", first)
                draw_parts(fx - 4, y, segs, angle=90)
                draw_parts(fx + fw + 9.5, y, segs, angle=90)
                first = False
            n += sp

    def _latlon_step(self):
        s = self.layout.scale
        return 1 / 60 if s <= 30000 else (2.5 / 60 if s <= 70000 else 5 / 60)

    def _draw_latlon_grid(self, c, sheet, P, frame):
        fx, fy, fw, fh = frame
        corners = [self.unproject(e, n) for e, n in ((sheet.e0, sheet.n0), (sheet.e0, sheet.n1),
                                                      (sheet.e1, sheet.n0), (sheet.e1, sheet.n1))]
        la0, la1 = min(p[0] for p in corners), max(p[0] for p in corners)
        lo0, lo1 = min(p[1] for p in corners), max(p[1] for p in corners)
        st = self._latlon_step()
        c.stroke_color(*C_LATLON)
        c.line_width(0.35)
        c.dash((3, 2))
        lat = math.ceil(la0 / st) * st
        while lat <= la1 + 1e-12:
            pts = [P(*self.project(lat, lo0 + (lo1 - lo0) * t / 20)) for t in range(21)]
            c.polyline(pts)
            c.stroke()
            lbl = geo.format_dms(lat, "N", "S").replace(".0\"", "\"").replace("00.0\"", "00\"")
            lbl = lbl.split("'")[0] + "'" + lbl[-1]
            yy = min(max(pts[1][1], fy + 4), fy + fh - 4)
            c.text(fx + 3, yy + 1.5, lbl, 5.5, REGULAR, halo=HALO, color=C_LATLON)
            lat += st
        lon = math.ceil(lo0 / st) * st
        while lon <= lo1 + 1e-12:
            pts = [P(*self.project(la0 + (la1 - la0) * t / 20, lon)) for t in range(21)]
            c.polyline(pts)
            c.stroke()
            lbl = geo.format_dms(lon, "E", "W")
            lbl = lbl.split("'")[0] + "'" + lbl[-1]
            c.text(pts[1][0] + 1.5, fy + 4, lbl, 5.5, REGULAR, angle=90, halo=HALO, color=C_LATLON)
            lon += st
        c.dash()

    # -- margin panel
    def _panel(self, c, sheet, frame):
        """Bottom panel. The full-width footer (grid, declination, sources) is laid out first;
        the three columns above it are then fitted into the space left, so nothing overlaps."""
        o, L = self.o, self.layout
        fx, fy, fw, fh = frame
        top = fy - lay.LABEL_BAND - 4
        bottom = lay.OUTER_MARGIN
        x0, x1 = fx, fx + fw
        width = fw
        col_a = width * 0.40
        col_b = width * 0.15
        ax, bx, cx = x0, x0 + col_a + 6, x0 + col_a + col_b + 12
        # footer, bottom up
        zone = "%d%s" % (self.zone, "S" if self.south else "N")
        grid_txt = ("UTM zone %s, grid every %s m, WGS84 datum (NAD83 agrees within about 1-2 m). "
                    % (zone, fmt_int(self.grid_spacing())) if o.grid in ("utm", "both")
                    else "UTM zone %s, WGS84 datum. " % zone)
        corners = [self.unproject(sheet.e0, sheet.n1), self.unproject(sheet.e1, sheet.n0)]
        grid_txt += "Map corners (lat, lon): NW %.4f, %.4f; SE %.4f, %.4f." % (
            corners[0][0], corners[0][1], corners[1][0], corners[1][1])
        lat, lon = self.unproject((sheet.e0 + sheet.e1) / 2, (sheet.n0 + sheet.n1) / 2)
        decl = ("Magnetic declination is not printed because it changes every year: look up today's value for "
                "%.4f, %.4f at NOAA (%s) and set your compass." % (lat, lon,
                                                                   NOAA_DECLINATION_URL.replace("https://", "")))
        src = []
        if self.grids:
            att = getattr(self.dem, "attribution", None)
            src.append(att(self.sheet_bbox_ll(sheet)) if att else self.dem.source)
        if self.feats is not None and sheet.number not in getattr(self, "osm_missing", ()):
            src.append("Map features \xa9 OpenStreetMap contributors (ODbL), vector tiles by OpenFreeMap "
                       "(OpenMapTiles schema)")
        src_txt = ("; ".join(src) + ". " if src else "") + "Data retrieved and map made %s." % o.date
        lines = []
        for t in (grid_txt, decl):
            lines += [(ln, 5.4, REGULAR, 6.3) for ln in wrap(t, 5.4, REGULAR, width)]
        zn = self.zone_note(sheet)
        if zn:
            lines += [(ln, 5.8, BOLD, 6.8) for ln in wrap(zn, 5.8, BOLD, width)]
        lines += [(ln, 5.0, REGULAR, 5.8) for ln in wrap(src_txt, 5.0, REGULAR, width)]
        yy = bottom + 9 + sum(ln[3] for ln in lines[1:])
        footer_top = yy + 0.75 * lines[0][1]
        for ln, size, font, lead in lines:
            c.text(x0, yy, ln, size, font)
            yy -= lead
        c.text(x0, bottom + 1, DISCLAIMER + " Print at 100% (actual size).", 6.0, BOLD)
        c.text(x1, bottom + 1, CREDIT, 5.0, REGULAR, align="right", color=(0.35, 0.35, 0.35))
        floor_y = footer_top + 3.0   # lowest baseline-descender any column may reach
        # column A: title, route facts, scale, scale bars, contour note
        title = o.title
        tsize = 13.0
        while text_width(title, tsize, BOLD) > col_a and tsize > 8:
            tsize -= 0.5
        info = []
        if self.lines and getattr(self, "route_stats", None):
            st = self.route_stats
            parts = ["Track %s" % self.dist_text(st["distance_m"])]
            if "gain_m" in st:
                u = o.units
                f = FT if u == "ft" else 1.0
                parts.append("about %s %s up and %s %s down" % (fmt_int(st["gain_m"] / f), u,
                                                                 fmt_int(st["loss_m"] / f), u))
                parts.append("high point %s %s (from the elevation model)" % (fmt_int(st["high_m"] / f), u))
            info.append("; ".join(parts) + ".")
        if o.subtitle:
            info.insert(0, o.subtitle)
        if len(L.sheets) > 1:
            nb = ", ".join("%s %d" % (k, v) for k, v in sheet.neighbors.items())
            info.append("Sheet %d of %d (index on page 1). Adjacent: %s." % (sheet.number, len(L.sheets),
                                                                          nb or "none"))
        if sheet.number in getattr(self, "osm_missing", ()):
            info.append("OpenStreetMap trails, roads and names are not shown on this sheet (download limit).")
        if self.grids and o.contours and sheet.number in self.grids:
            u = "feet" if o.units == "ft" else "meters"
            ci = "Contour interval %s %s, index contours every %s %s. Elevations in %s." % (
                fmt_int(self.interval), u, fmt_int(self.interval * self.index_every), u, u)
        elif sheet.number in getattr(self, "dem_bad_sheets", ()):
            ci = "No contours or shaded relief: the elevation data for this sheet is defective."
        elif o.contours or o.hillshade:
            ci = "No contours (elevation data not used)."
        else:
            ci = "No contours (turned off)."
        bars = [(MILE, "mi"), (1000.0, "km")] if o.units == "ft" else [(1000.0, "km"), (MILE, "mi")]
        # try roomy, then tighter settings until column A ends above the footer
        for info_sz, info_lead, bar_gap, nbars in ((6.2, 7.4, 16, 2), (6.2, 7.4, 13, 2), (5.8, 6.8, 13, 2),
                                                   (5.8, 6.8, 13, 1), (5.4, 6.2, 12, 1)):
            info_lines = [ln for line in info for ln in wrap(line, info_sz, REGULAR, col_a)]
            ci_lines = wrap(ci, info_sz, REGULAR, col_a)
            need = (12 + 10 + info_lead * len(info_lines) + 4 + 12 + bar_gap * nbars - 3
                    + info_lead * (len(ci_lines) - 1) + 0.25 * info_sz)
            if top - need >= floor_y:
                break
        y = top - 12
        c.text(ax, y, title, tsize, BOLD)
        y -= 10
        for ln in info_lines:
            c.text(ax, y, ln, info_sz, REGULAR)
            y -= info_lead
        y -= 4
        c.text(ax, y, "Scale 1:{:,}".format(L.scale), 9, BOLD)
        extra = self.scale_words()
        if extra:
            c.text(ax + text_width("Scale 1:{:,}".format(L.scale), 9, BOLD) + 5, y, extra, 6.2, REGULAR)
        y -= 12
        k = lay.PT_PER_M / L.scale
        for unit_m, name in bars[:nbars]:
            self._scale_bar(c, ax + 4, y, col_a - 50, k, unit_m, name)
            y -= bar_gap
        y += 3
        for ln in ci_lines:
            c.text(ax, y, ln, info_sz, REGULAR)
            y -= info_lead
        # column B: north arrow and grid convergence
        self._north_arrow(c, bx + col_b / 2 - 6, top - 30)
        yb = top - 50
        g = self.gamma
        tn = "True north is %.1f\xb0 %s of grid north (the top of the page)." % (
            abs(g), "east" if g < 0 else "west")
        if abs(g) < 0.05:
            tn = "True north and grid north (the top of the page) agree within 0.1\xb0."
        for ln in wrap(tn, 5.6, REGULAR, col_b):
            c.text(bx, yb, ln, 5.6, REGULAR)
            yb -= 6.6
        # column C: legend
        self._legend(c, cx, top - 6, x1 - cx, floor_y)

    def scale_words(self):
        s = self.layout.scale
        if self.o.units == "ft":
            return {24000: "1 inch = 2,000 feet", 31680: "2 inches = 1 mile", 62500: "about 1 inch = 1 mile",
                    63360: "1 inch = 1 mile"}.get(s, "1 inch = {:,} feet".format(int(round(s / 12))))
        return "1 cm = {:,} m".format(int(round(s / 100)))

    def sheet_bbox_ll(self, sheet):
        """(south, west, north, east) of a sheet; longitudes continuous across 180."""
        pts = [self.unproject(e, n) for e in (sheet.e0, (sheet.e0 + sheet.e1) / 2, sheet.e1)
               for n in (sheet.n0, (sheet.n0 + sheet.n1) / 2, sheet.n1)]
        lons = [terrain.unwrap_lon(p[1], self.center[1]) for p in pts]
        return (min(p[0] for p in pts), min(lons), max(p[0] for p in pts), max(lons))

    def zone_note(self, sheet):
        """Warning when part of the sheet lies in another UTM zone or hemisphere, or None."""
        mine = "%d%s" % (self.zone, "S" if self.south else "N")
        notes = []
        others = set()
        south_part = north_part = False
        for e in (sheet.e0, (sheet.e0 + sheet.e1) / 2, sheet.e1):
            for n in (sheet.n0, (sheet.n0 + sheet.n1) / 2, sheet.n1):
                lat, lon = self.unproject(e, n)
                z = geo.utm_zone(lat, lon)
                if z != self.zone:
                    others.add(z)
                south_part |= lat < 0
                north_part |= lat >= 0
        for z in sorted(others):
            west_edge = -180 + 6 * (self.zone - 1)
            if z == (self.zone - 2) % 60 + 1:   # the zone to the west
                where = "West of %s" % _lon_txt(west_edge)
            elif z == self.zone % 60 + 1:       # the zone to the east
                where = "East of %s" % _lon_txt(west_edge + 6)
            else:
                where = "In part of this sheet"
            notes.append("%s a GPS on automatic zone shows UTM zone %d; set it to zone %s to match this grid."
                         % (where, z, mine))
        if (self.south and north_part) or (not self.south and south_part):
            notes.append("This sheet crosses the equator: a GPS on automatic settings switches hemisphere; "
                         "set it to zone %s to match this grid." % mine)
        return " ".join(notes) or None

    def _scale_bar(self, c, x, y, maxw, k, unit_m, label):
        # choose a nice total length in units that fits maxw points
        max_units = maxw / (unit_m * k)
        steps = [0.1, 0.2, 0.25, 0.5, 1, 2, 3, 4, 5, 10, 20, 25, 50]
        total = max([s for s in steps if s <= max_units] or [steps[0]])
        nseg = {0.1: 2, 0.2: 4, 0.25: 5, 0.5: 5, 1: 4, 2: 4, 3: 3, 4: 4, 5: 5, 10: 5, 20: 4, 25: 5, 50: 5}[total]
        seg_w = total * unit_m * k / nseg
        h = 3.2
        c.line_width(0.5)
        c.stroke_color(*BLACK)
        for i in range(nseg):
            c.fill_color(*(BLACK if i % 2 == 0 else WHITE))
            c.rect(x + i * seg_w, y, seg_w, h)
            c.fill_stroke()
        for i in range(nseg + 1):
            v = total * i / nseg
            txt = ("%g" % round(v, 3))
            if i == nseg:
                name = "mile" if label == "mi" else "kilometer"
                txt += " " + name + ("" if total == 1 else "s")
            c.text(x + i * seg_w, y + h + 1.8, txt, 5.4, REGULAR, align="center" if i < nseg else "left")

    def _north_arrow(self, c, x, y):
        c.fill_color(*BLACK)
        c.polyline([(x, y + 16), (x - 5, y - 6), (x, y - 2), (x + 5, y - 6)], close=True)
        c.fill()
        c.text(x, y + 18.5, "N", 9, BOLD, align="center")
        c.text(x + 8, y - 4, "grid north", 5.2, REGULAR)

    def _legend(self, c, x, y, width, floor_y=None):
        items = []
        if self.lines:
            items += [("track", "Your route (track)"), ("start", "Start"), ("finish", "Finish"),
                      ("tick", "Distance marker (%s)" % ("miles" if self.o.units == "ft" else "km"))]
        if getattr(self, "_wpts_drawn", False):
            items.append(("wpt", "Waypoint"))
        if self.grids and self.o.contours:
            items += [("contour", "Contour"), ("index", "Index contour")]
        if self.feats is not None:
            items += [("path", "Trail or path"), ("trackroad", "Track (4WD)"), ("minor", "Road"),
                      ("major", "Highway"), ("stream", "Stream"), ("water", "Water"), ("wood", "Woods")]
            if self.feats.ice:
                items.append(("ice", "Glacier"))
            items += [("park", "Park or wilderness boundary"), ("peak", "Summit, elevation")]
        if self.o.grid in ("utm", "both"):
            items.append(("grid", "UTM grid (%s m)" % fmt_int(self.grid_spacing())))
        if self.o.grid in ("latlon", "both"):
            items.append(("latlon", "Latitude/longitude"))
        c.text(x, y - 2, "Legend", 7, BOLD)
        avail = (y - 12 - floor_y) if floor_y is not None else 1e9
        # roomy first; then more columns, tighter rows and smaller type until it fits above the footer
        choice = None
        for row_h, fsize in ((8.2, 5.8), (7.2, 5.4), (6.4, 5.0)):
            for ncol in (2, 3):
                per_col = int(math.ceil(len(items) / float(ncol)))
                colw = width / ncol
                if (per_col - 1) * row_h + 2 <= avail and \
                        all(text_width(lbl, fsize, REGULAR) + 20 <= colw - 2 for _, lbl in items):
                    choice = (row_h, fsize, per_col, colw)
                    break
            if choice:
                break
        if choice is None:
            choice = (6.4, 5.0, int(math.ceil(len(items) / 3.0)), width / 3)
        row_h, fsize, per_col, colw = choice
        for i, (kind, label) in enumerate(items):
            col, row = divmod(i, per_col)
            lx = x + col * colw
            ly = y - 12 - row * row_h
            sx = lx
            c.dash()
            c.line_cap(1)
            if kind == "track":
                c.stroke_color(*WHITE)
                c.line_width(3.4)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
                c.stroke_color(*C_TRACK)
                c.line_width(1.7)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
            elif kind == "start":
                c.fill_color(*C_START)
                c.stroke_color(*WHITE)
                c.line_width(0.8)
                c.circle(sx + 8, ly + 2, 3.2)
                c.fill_stroke()
            elif kind == "finish":
                c.fill_color(*C_FINISH)
                c.rect(sx + 5, ly - 1, 6, 6)
                c.fill()
            elif kind == "tick":
                c.stroke_color(*BLACK)
                c.line_width(1.0)
                c.polyline([(sx + 8, ly - 1), (sx + 8, ly + 5)])
                c.stroke()
            elif kind == "wpt":
                c.fill_color(0.1, 0.1, 0.1)
                c.circle(sx + 8, ly + 2, 2.2)
                c.fill()
            elif kind in ("contour", "index"):
                c.stroke_color(*C_CONTOUR)
                c.line_width(0.3 if kind == "contour" else 0.7)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
            elif kind in ("path", "trackroad", "minor"):
                c.stroke_color(0.15, 0.15, 0.15)
                c.line_width({"path": 0.6, "trackroad": 0.75, "minor": 0.9}[kind])
                c.dash({"path": (2.2, 1.3), "trackroad": (4, 1.5), "minor": ()}[kind])
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
                c.dash()
            elif kind == "major":
                c.stroke_color(0.25, 0.25, 0.25)
                c.line_width(2.4)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
                c.stroke_color(1, 0.93, 0.70)
                c.line_width(1.3)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
            elif kind == "stream":
                c.stroke_color(*C_WATER)
                c.line_width(0.6)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
            elif kind in ("water", "wood", "ice"):
                c.fill_color(*{"water": C_WATER_FILL, "wood": C_WOOD, "ice": C_ICE}[kind])
                c.stroke_color(*{"water": C_WATER, "wood": C_WOOD, "ice": C_ICE_EDGE}[kind])
                c.line_width(0.4)
                c.rect(sx + 2, ly - 1, 12, 6)
                c.fill_stroke()
            elif kind == "park":
                c.stroke_color(*C_PARK)
                c.line_width(0.8)
                c.dash((5, 2))
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
                c.dash()
            elif kind == "peak":
                c.fill_color(0.15, 0.1, 0.05)
                c.polyline([(sx + 5.4, ly), (sx + 10.6, ly), (sx + 8, ly + 4.4)], close=True)
                c.fill()
            elif kind == "grid":
                c.stroke_color(*C_GRID)
                c.line_width(0.3)
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
            elif kind == "latlon":
                c.stroke_color(*C_LATLON)
                c.line_width(0.35)
                c.dash((3, 2))
                c.polyline([(sx, ly + 2), (sx + 16, ly + 2)])
                c.stroke()
                c.dash()
            c.text(sx + 20, ly, label, fsize, REGULAR)

    # ------------------------------------------------------------ index page
    def _index_page(self):
        L = self.layout
        pw, ph = lay.page_size(L.paper, "portrait")
        c = pdfgen.Canvas(pw, ph)
        fx, fy, fw, fh = lay.frame_box(L.paper, "portrait")
        e0 = min(s.e0 for s in L.sheets)
        e1 = max(s.e1 for s in L.sheets)
        n0 = min(s.n0 for s in L.sheets)
        n1 = max(s.n1 for s in L.sheets)
        k = min(fw / (e1 - e0), fh / (n1 - n0)) * 0.94
        ox = fx + (fw - (e1 - e0) * k) / 2
        oy = fy + (fh - (n1 - n0) * k) / 2

        def P(e, n):
            return (ox + (e - e0) * k, oy + (n - n0) * k)

        c.stroke_color(*BLACK)
        c.line_width(0.8)
        c.rect(fx, fy, fw, fh)
        c.stroke()
        # light UTM grid
        sp = lay.nice_step((e1 - e0) / 8)
        sp = max(sp, 1000.0)
        c.stroke_color(0.75, 0.75, 0.75)
        c.line_width(0.3)
        e = math.ceil(e0 / sp) * sp
        while e <= e1:
            c.polyline([P(e, n0), P(e, n1)])
            c.stroke()
            e += sp
        n = math.ceil(n0 / sp) * sp
        while n <= n1:
            c.polyline([P(e0, n), P(e1, n)])
            c.stroke()
            n += sp
        c.save()
        c.clip_rect(fx, fy, fw, fh)  # roads and tracks reach past the sheets; keep them in the frame
        if self.feats is not None:
            c.stroke_color(0.3, 0.3, 0.3)
            c.line_width(0.6)
            for cls, sub, b, pts in self.feats.roads:
                if cls in osm_major():
                    c.polyline([P(*p) for p in pts])
                    c.stroke()
        for ln in self.lines:
            pts = [P(*p) for p in ln["utm"]]
            c.stroke_color(*WHITE)
            c.line_width(3.0)
            c.polyline(pts)
            c.stroke()
            c.stroke_color(*C_TRACK)
            c.line_width(1.5)
            c.polyline(pts)
            c.stroke()
        c.restore()
        for s in L.sheets:
            a = P(s.e0, s.n0)
            b = P(s.e1, s.n1)
            c.stroke_color(0.1, 0.1, 0.6)
            c.line_width(1.0)
            c.rect(a[0], a[1], b[0] - a[0], b[1] - a[1])
            c.stroke()
            c.text(a[0] + 6, b[1] - 20, str(s.number), 16, BOLD, color=(0.1, 0.1, 0.6), halo=(2.5, WHITE))
        off = {id(w) for w in getattr(self, "wpts_off", [])}
        shown = [w for w in self.wpts if id(w) not in off]
        space = LabelSpace((fx, fy, fw, fh))
        for w in shown:
            x, y = P(*w["utm"])
            space.add(LabelSpace.box(x, y, 4, 4, 0, 0.5))
        for w in shown:
            x, y = P(*w["utm"])
            c.fill_color(0.1, 0.1, 0.1)
            c.stroke_color(*WHITE)
            c.line_width(0.6)
            c.circle(x, y, 1.8)
            c.fill_stroke()
            name = w.get("name") or ""
            if name and len(shown) <= 60:
                for dx, dy, al in ((4, -2, "left"), (-4, -2, "right"), (0, 4, "center"), (0, -8, "center")):
                    box = text_box(x + dx, y + dy, name, 5.5, REGULAR, 0, al)
                    if space.free(box):
                        space.add(box)
                        c.text(x + dx, y + dy, name, 5.5, REGULAR, align=al, halo=(1.2, WHITE))
                        break
        if self.lines:
            x, y = P(*self.lines[0]["utm"][0])
            c.fill_color(*C_START)
            c.stroke_color(*WHITE)
            c.circle(x, y, 3.8)
            c.fill_stroke()
        top = fy - lay.LABEL_BAND - 4
        c.text(fx, top - 12, "%s: index of sheets" % self.o.title, 13, BOLD)
        y = top - 26
        txt = ("%d sheets at 1:{:,} on %s paper, %s. Sheets overlap by about %d mm. This index page is not to "
               "a standard scale and is not for navigation. Light grid: UTM zone %d%s every %s m."
               ).format(L.scale) % (len(L.sheets), L.paper.upper() if L.paper == "a4" else "Letter",
                                    L.orientation, round(self.o.overlap_mm), self.zone,
                                    "S" if self.south else "N", fmt_int(sp))
        if self.feats is not None and any(cls in osm_major() for cls, _, _, _ in self.feats.roads):
            txt += (" Grey lines: major roads. Roads \xa9 OpenStreetMap contributors (ODbL), vector tiles by "
                    "OpenFreeMap (OpenMapTiles schema).")
        for ln in wrap(txt, 7, REGULAR, fw):
            c.text(fx, y, ln, 7, REGULAR)
            y -= 9
        if self.lines and getattr(self, "route_stats", None):
            c.text(fx, y, "Track length %s. Sheets are numbered in route order." %
                   self.dist_text(self.route_stats["distance_m"]), 7, REGULAR)
            y -= 9
        c.text(fx, lay.OUTER_MARGIN + 1, DISCLAIMER, 6.0, BOLD)
        c.text(fx + fw, lay.OUTER_MARGIN + 1, CREDIT, 5.0, REGULAR, align="right", color=(0.35, 0.35, 0.35))
        return c


def _lon_txt(lon):
    lon = ((lon + 180) % 360) - 180
    return "%d\xb0%s" % (abs(round(lon)), "W" if lon < 0 else "E") if lon not in (0, -180) else \
        ("0\xb0" if lon == 0 else "180\xb0")


def osm_tile_cap():
    import osm
    return osm.MAX_TILES


def _num_ranges(nums):
    """[1, 2, 3, 5] -> '1-3, 5'."""
    out, nums = [], sorted(nums)
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else "%d-%d" % (nums[i], nums[j]))
        i = j + 1
    return ", ".join(out)


def osm_major():
    return {"motorway", "trunk", "primary", "secondary", "tertiary"}
