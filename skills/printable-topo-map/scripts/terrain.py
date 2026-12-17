"""Elevation from AWS Terrain Tiles (Terrarium PNG), DEM grids on the UTM plane, hillshade.

Terrarium encoding: elevation_m = R * 256 + G + B / 256 - 32768.
Tiles: https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png
"""
import math
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor

import attribution
import geo
from layout import TooBig
from net import CorruptDataError

TERRARIUM_URL = "https://elevation-tiles-prod.s3.amazonaws.com/terrarium/{z}/{x}/{y}.png"
TERRARIUM_SOURCE = ("Elevation: Terrain Tiles on AWS Open Data (Tilezen/Mapzen; sources include "
                    "USGS 3DEP, SRTM, GMTED2010, ETOPO1 and national datasets)")


class PNGError(ValueError):
    pass


def decode_png(data):
    """Decode a non-interlaced 8-bit PNG (gray, RGB, palette, gray+alpha, RGBA).

    Returns (width, height, channels, rows) where rows are bytearrays and channels
    is 1 (gray), 3 (RGB; palette is expanded) or 4 (RGBA). Alpha in gray+alpha is dropped.
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise PNGError("not a PNG file")
    pos, idat, palette = 8, [], None
    width = height = ctype = None
    while pos + 8 <= len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            width, height, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or interlace != 0 or ctype not in (0, 2, 3, 4, 6):
                raise PNGError("unsupported PNG (depth %d, color type %d, interlace %d)"
                               % (depth, ctype, interlace))
        elif typ == b"PLTE":
            palette = body
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
        pos += 12 + ln
    if width is None:
        raise PNGError("PNG has no IHDR")
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error as e:
        raise PNGError("corrupt PNG data: %s" % e)
    stride = width * bpp
    if len(raw) < (stride + 1) * height:
        raise PNGError("truncated PNG data")
    rows = []
    prev = bytearray(stride)
    i = 0
    for _ in range(height):
        f = raw[i]
        line = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if f == 0:
            pass
        elif f == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif f == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif f == 3:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((a + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(stride):
                if x >= bpp:
                    a, c = line[x - bpp], prev[x - bpp]
                else:
                    a = c = 0
                b = prev[x]
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[x] = (line[x] + pr) & 255
        else:
            raise PNGError("bad PNG filter type %d" % f)
        rows.append(line)
        prev = line
    channels = bpp
    if ctype == 3:
        if palette is None:
            raise PNGError("palette PNG without PLTE")
        rows = [bytearray(b for idx in r for b in palette[idx * 3:idx * 3 + 3]) for r in rows]
        channels = 3
    elif ctype == 4:
        rows = [r[0::2] for r in rows]
        channels = 1
    return width, height, channels, rows


def terrarium_elevations(png_bytes):
    """Decode a Terrarium tile into a flat list of elevations (meters), row-major."""
    w, h, ch, rows = decode_png(png_bytes)
    if ch < 3:
        raise PNGError("Terrarium tiles must be RGB")
    out = []
    for r in rows:
        out.extend(r[x] * 256 + r[x + 1] + r[x + 2] / 256.0 - 32768 for x in range(0, w * ch, ch))
    return w, h, out


def zoom_for_scale(scale):
    """Terrarium zoom whose pixels are a bit finer than 0.5 mm on paper."""
    if scale <= 30000:
        return 14
    if scale <= 70000:
        return 13
    if scale <= 150000:
        return 12
    if scale <= 300000:
        return 11
    if scale <= 600000:
        return 10
    return 9


MAX_TILES_PER_GRID = 300    # one sheet never needs more than about 40 at the zoom chosen for its scale
MAX_TILES_TOTAL = 1500      # whole job (30 sheets), keeps downloads and the disk cache bounded


def unwrap_lon(lon, ref):
    """Longitude shifted by 360 degrees to lie within 180 of ref (continuous across 180)."""
    return ref + ((lon - ref + 180.0) % 360.0) - 180.0


class TerrariumDEM:
    """Elevation provider backed by Terrarium tiles at one zoom level."""

    source = TERRARIUM_SOURCE

    def __init__(self, fetcher, zoom=14, workers=8):
        self.fetcher = fetcher
        self.zoom = zoom
        self.workers = workers
        self._tiles = {}
        self.last_seams = (0, 0)   # (bad, total) tile seams of the last grid()
        self.seams_repaired = 0    # tiles with a straight source-data step smoothed

    def _load(self, key):
        tx, ty = key  # already wrapped
        url = TERRARIUM_URL.format(z=self.zoom, x=tx, y=ty)
        rel = "terrarium/%d/%d/%d.png" % (self.zoom, tx, ty)
        for attempt in (0, 1):
            data = self.fetcher.fetch(url, rel, refresh=attempt == 1)
            try:
                w, h, elev = terrarium_elevations(data)
                if w != 256 or h != 256:
                    raise PNGError("unexpected tile size %dx%d" % (w, h))
                if repair_source_seams(elev):
                    self.seams_repaired += 1
                return elev
            except PNGError as e:
                err = e
                self.fetcher.discard(rel)  # never keep a corrupt tile in the cache
        raise CorruptDataError("elevation tile %s is corrupt even after downloading it again (%s); "
                               "cache file: %s" % (url, err, self.fetcher.path(rel)))

    def _key(self, tx, ty):
        return (tx % (2 ** self.zoom), ty)

    def ensure(self, keys):
        todo = sorted({self._key(*k) for k in keys} - set(self._tiles))
        if not todo:
            return
        if len(self._tiles) + len(todo) > MAX_TILES_TOTAL:
            raise TooBig("this map would need more than %d elevation tiles; choose a smaller scale or a "
                         "smaller area, or split the route" % MAX_TILES_TOTAL)
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            for k, v in zip(todo, ex.map(self._load, todo)):
                self._tiles[k] = v

    def resolution_m(self, lat):
        return geo.ground_resolution(lat, self.zoom)

    @staticmethod
    def attribution(bbox):
        """Required notices for the datasets that cover bbox (south, west, north, east)."""
        return attribution.text_for(bbox)

    def grid(self, zone, south, e_west, n_north, step, nx, ny, lattice=8):
        """Elevations (m) on a regular UTM grid. rows[i][j] is at
        (e_west + j*step, n_north - i*step); row 0 is the northern edge."""
        z = self.zoom
        # exact mercator pixel coordinates on a coarse lattice, bilinear in between
        li = list(range(0, ny, lattice)) + ([ny - 1] if (ny - 1) % lattice else [])
        lj = list(range(0, nx, lattice)) + ([nx - 1] if (nx - 1) % lattice else [])
        lat_px = {}
        ref = geo.from_utm(e_west + (nx - 1) * step / 2, n_north - (ny - 1) * step / 2, zone, south)[1]
        for i in li:
            for j in lj:
                lat, lon = geo.from_utm(e_west + j * step, n_north - i * step, zone, south)
                # continuous across 180 degrees: only the tile index is wrapped, at fetch time
                lat_px[(i, j)] = geo.mercator_px(lat, unwrap_lon(lon, ref), z)
        xs = [p[0] for p in lat_px.values()]
        ys = [p[1] for p in lat_px.values()]
        tx0, tx1 = int(math.floor(min(xs) / 256 - 0.01)), int(math.floor(max(xs) / 256 + 0.01))
        ty0, ty1 = int(math.floor(min(ys) / 256 - 0.01)), int(math.floor(max(ys) / 256 + 0.01))
        ty0, ty1 = max(ty0, 0), min(ty1, 2 ** z - 1)
        keys = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
        if len(keys) > MAX_TILES_PER_GRID:
            raise TooBig("one map sheet would need %d elevation tiles at zoom %d; choose a smaller scale"
                         % (len(keys), z))
        self.ensure(keys)
        self.last_seams = seam_report(self._tiles, keys, z)
        mw = (tx1 - tx0 + 1) * 256
        mh = (ty1 - ty0 + 1) * 256
        mosaic = [0.0] * (mw * mh)
        for (tx, ty) in keys:
            t = self._tiles[self._key(tx, ty)]
            ox, oy = (tx - tx0) * 256, (ty - ty0) * 256
            for r in range(256):
                base = (oy + r) * mw + ox
                mosaic[base:base + 256] = t[r * 256:(r + 1) * 256]
        bx, by = tx0 * 256 + 0.5, ty0 * 256 + 0.5  # pixel centers
        nli, nlj = len(li), len(lj)
        col_seg = []
        for j in range(nx):
            k = min(j // lattice, nlj - 2) if nlj > 1 else 0
            ja, jb = lj[k], lj[min(k + 1, nlj - 1)]
            col_seg.append((ja, jb, 0.0 if jb == ja else (j - ja) / (jb - ja)))
        rows = []
        for i in range(ny):
            k = min(i // lattice, nli - 2) if nli > 1 else 0
            ia, ib = li[k], li[min(k + 1, nli - 1)]
            fi = 0.0 if ib == ia else (i - ia) / (ib - ia)
            edge = {}
            for j0 in lj:
                a, b = lat_px[(ia, j0)], lat_px[(ib, j0)]
                edge[j0] = (a[0] + (b[0] - a[0]) * fi - bx, a[1] + (b[1] - a[1]) * fi - by)
            row = []
            for (ja, jb, fj) in col_seg:
                l, r = edge[ja], edge[jb]
                px = l[0] + (r[0] - l[0]) * fj
                py = l[1] + (r[1] - l[1]) * fj
                x0 = int(px)
                y0 = int(py)
                if x0 < 0:
                    x0 = 0
                elif x0 > mw - 2:
                    x0 = mw - 2
                if y0 < 0:
                    y0 = 0
                elif y0 > mh - 2:
                    y0 = mh - 2
                fx = px - x0
                fy = py - y0
                fx = 0.0 if fx < 0 else (1.0 if fx > 1 else fx)
                fy = 0.0 if fy < 0 else (1.0 if fy > 1 else fy)
                k2 = y0 * mw + x0
                e00 = mosaic[k2]
                e10 = mosaic[k2 + 1]
                e01 = mosaic[k2 + mw]
                e11 = mosaic[k2 + mw + 1]
                top = e00 + (e10 - e00) * fx
                row.append(top + (e01 + (e11 - e01) * fx - top) * fy)
            rows.append(row)
        return rows

    def sample_points(self, latlons):
        """Bilinear elevations at (lat, lon) points."""
        z = self.zoom
        if not latlons:
            return []
        ref = latlons[0][1]
        pxs = [geo.mercator_px(la, unwrap_lon(lo, ref), z) for la, lo in latlons]
        keys = set()
        for px, py in pxs:
            for dx in (-0.5, 0.5):
                for dy in (-0.5, 0.5):
                    keys.add((int((px + dx) // 256), int(max(0, min(2 ** z * 256 - 1, py + dy)) // 256)))
        self.ensure(keys)
        out = []
        n = 2 ** z * 256

        def px_val(x, y):
            y = max(0, min(n - 1, y))
            t = self._tiles[self._key(x // 256, y // 256)]
            return t[(y % 256) * 256 + (x % 256)]

        for px, py in pxs:
            x, y = px - 0.5, py - 0.5
            x0, y0 = int(math.floor(x)), int(math.floor(y))
            fx, fy = x - x0, y - y0
            e00, e10 = px_val(x0, y0), px_val(x0 + 1, y0)
            e01, e11 = px_val(x0, y0 + 1), px_val(x0 + 1, y0 + 1)
            out.append((e00 * (1 - fx) + e10 * fx) * (1 - fy) + (e01 * (1 - fx) + e11 * fx) * fy)
        return out


class FunctionDEM:
    """Elevation provider from a function f(easting, northing) -> meters (tests, demos)."""

    source = "Elevation: synthetic test surface"

    def __init__(self, func, resolution=10.0):
        self.func = func
        self.res = resolution

    def resolution_m(self, lat):
        return self.res

    def grid(self, zone, south, e_west, n_north, step, nx, ny, lattice=8):
        f = self.func
        return [[f(e_west + j * step, n_north - i * step) for j in range(nx)] for i in range(ny)]

    def sample_points(self, latlons):
        out = []
        for la, lo in latlons:
            e, n = geo.to_utm(la, lo)[:2]
            out.append(self.func(e, n))
        return out


# Places where dry land lies below sea level, so negative elevations there are real:
# (south, west, north, east, lowest dry land in m, name). Everywhere else Terrarium values
# below 0 m are sea-floor depths (the tiles include bathymetry) or data voids.
DEPRESSIONS = [
    (35.5, -117.6, 37.0, -116.3, -90.0, "Death Valley"),
    (32.4, -116.4, 33.8, -115.3, -80.0, "Salton Trough"),
    (29.5, 34.9, 33.0, 36.0, -440.0, "Dead Sea and Jordan Valley"),
    (36.5, 44.0, 48.5, 56.0, -30.0, "Caspian Depression"),
    (28.5, 25.5, 31.0, 29.5, -135.0, "Qattara Depression"),
    (42.3, 88.5, 43.3, 90.0, -155.0, "Turpan Depression"),
    (13.0, 39.8, 14.8, 41.0, -130.0, "Danakil Depression"),
    (11.4, 42.2, 11.9, 42.6, -160.0, "Lake Assal"),
    (-29.5, 136.5, -27.5, 138.5, -16.0, "Lake Eyre"),
    (18.3, -72.0, 18.6, -71.4, -46.0, "Lake Enriquillo"),
    (-49.8, -68.6, -49.3, -68.1, -110.0, "Gran Bajo de San Julian"),
]
SEA_COAST_M = 25.0      # a below-floor patch whose rim is lower than floor + this is sea, not a void


def depression_floor(bbox):
    """Lowest real land elevation (m, <= 0) for an area (south, west, north, east): 0 except in
    the known land depressions listed in DEPRESSIONS. Returns (floor, [names])."""
    s, w, n, e = bbox
    floor, names = 0.0, []
    for bs, bw, bn, be, low, name in DEPRESSIONS:
        if bs <= n and s <= bn:
            for shift in (0.0, 360.0, -360.0):
                if bw + shift <= e and w <= be + shift:
                    floor = min(floor, low)
                    names.append(name)
                    break
    return floor, names


def _fill_from_rim(a, nx, ny, cells):
    """Replace the values of `cells` (a set of flat indices) by inward averaging from their rim."""
    unknown = set(cells)
    frontier = [k for k in unknown if any(nb not in unknown for nb in _nbrs8(k, nx, ny))]
    while unknown:
        if not frontier:  # nothing known around (whole grid): leave as is
            break
        new = {}
        for k in frontier:
            vals = [a[nb] for nb in _nbrs8(k, nx, ny) if nb not in unknown]
            if vals:
                new[k] = sum(vals) / len(vals)
        if not new:
            break
        for k, v in new.items():
            a[k] = v
            unknown.discard(k)
        frontier = list({nb for k in new for nb in _nbrs8(k, nx, ny) if nb in unknown})


def _nbrs4(k, nx, ny):
    i, j = divmod(k, nx)
    if j > 0:
        yield k - 1
    if j < nx - 1:
        yield k + 1
    if i > 0:
        yield k - nx
    if i < ny - 1:
        yield k + nx


def _nbrs8(k, nx, ny):
    i, j = divmod(k, nx)
    for di in (-1, 0, 1):
        ii = i + di
        if 0 <= ii < ny:
            for dj in (-1, 0, 1):
                jj = j + dj
                if (di or dj) and 0 <= jj < nx:
                    yield ii * nx + jj


def clean_elevations(rows, step, floor=0.0, pit_m=None):
    """Mask sea-floor depths and repair data voids before contouring and shading.

    Terrarium tiles carry bathymetry (negative values under seas and sea lochs) and, in
    places, void pixels thousands of meters below their neighbours. Contouring those draws
    sea-floor contours and solid blobs, so:
    1. every patch (4-connected) of cells below `floor` (0 m, or the lowest dry land of a known
       depression such as Death Valley) is looked at: if its rim is near the floor it is sea or
       a sea loch and is set to `floor`; if its rim is higher land it is a void inside land
       and is filled from the rim;
    2. small pits (narrower than about 3 cells and more than `pit_m` below all four cells two
       steps away) are filled from their rim the same way.
    Returns (rows, stats) with stats = {"sea": cells set to floor, "void": cells filled}.
    """
    ny, nx = len(rows), len(rows[0])
    a = [v for r in rows for v in r]
    n = nx * ny
    stats = {"sea": 0, "void": 0}
    seen = bytearray(n)
    for k0 in range(n):
        if seen[k0] or a[k0] >= floor:
            continue
        comp, stack = [], [k0]
        seen[k0] = 1
        while stack:
            k = stack.pop()
            comp.append(k)
            for nb in _nbrs4(k, nx, ny):
                if not seen[nb] and a[nb] < floor:
                    seen[nb] = 1
                    stack.append(nb)
        cs = set(comp)
        rim = sorted({a[nb] for k in comp for nb in _nbrs4(k, nx, ny) if nb not in cs})
        if not rim or rim[len(rim) // 2] <= floor + SEA_COAST_M:
            for k in comp:
                a[k] = floor
            stats["sea"] += len(comp)
        else:
            _fill_from_rim(a, nx, ny, cs)
            stats["void"] += len(comp)
    # blocks raised or sunk behind impossible cliffs (a rectangle 230 m high in Loch Leven)
    stats["void"] += _fix_blocks(a, nx, ny, max(60.0, 4.0 * step))
    # small pits that stay above the floor (or sit in a depression)
    t = pit_m if pit_m is not None else max(25.0, 3.0 * step)
    done = bytearray(n)
    for i in range(2, ny - 2):
        base = i * nx
        for j in range(2, nx - 2):
            k = base + j
            if done[k]:
                continue
            v = a[k]
            ref = min(a[k - 2], a[k + 2], a[k - 2 * nx], a[k + 2 * nx])
            if v >= ref - t:
                continue
            level = ref - t / 2
            region, stack = {k}, [k]
            while stack and len(region) <= 200:
                q = stack.pop()
                for nb in _nbrs8(q, nx, ny):
                    if nb not in region and a[nb] < level:
                        region.add(nb)
                        stack.append(nb)
            if len(region) > 200:  # a real basin, not a pit
                continue
            for q in region:
                done[q] = 1
            _fill_from_rim(a, nx, ny, region)
            stats["void"] += len(region)
    out = [a[i * nx:(i + 1) * nx] for i in range(ny)]
    return out, stats


def repair_source_seams(elev, size=256, ramp=48):
    """Repair straight lines of bad data inside a tile, where source datasets meet (seen at
    5 degrees W in Scotland: a 2-pixel trench 200 m deep along one meridian).

    A boundary between two pixel columns (or rows) is suspect when the step across it has the
    same sign in at least 85% of the tile's rows, averages over 30 m and is more than 8 times
    the steps next to it; real cliffs are never that straight for a whole tile. Two suspect
    boundaries of opposite sign at most 4 pixels apart are a trench or ridge line: the pixels
    between are interpolated across. A lone suspect boundary is a step between datasets: each
    row's excess step is spread linearly over `ramp` pixels on both sides.
    Modifies elev (flat list) in place; returns the number of lines repaired."""
    fixed = 0
    for axis in (0, 1):  # 0: boundaries between columns, 1: between rows
        def at(r, c):
            return r * size + c if axis == 0 else c * size + r
        rows8 = range(0, size, 8)  # cheap screen on every 8th row first
        screen = [sum(abs(elev[at(r, c + 1)] - elev[at(r, c)]) for r in rows8) for c in range(size - 1)]
        cand = []
        for c in range(1, size - 2):
            ref = sorted(screen[max(0, c - 6):c - 1] + screen[c + 2:c + 7])
            if screen[c] > 30 * len(rows8) and screen[c] > 6 * max(ref[len(ref) // 2], 0.5 * len(rows8)):
                cand.append(c)
        if not cand:
            continue
        diffs = {c: [elev[at(r, c + 1)] - elev[at(r, c)] for r in range(size)]
                 for c in {c + o for c in cand for o in range(-6, 7) if 0 <= c + o < size - 1}}
        mean_abs = {c: sum(abs(v) for v in d) / size for c, d in diffs.items()}
        good = []
        for c in cand:
            d = diffs[c]
            ref = sorted(mean_abs[k] for k in list(range(c - 6, c - 1)) + list(range(c + 2, c + 7))
                         if k in mean_abs and k not in cand)
            ref = ref[len(ref) // 2] if ref else 0.0
            avg = sum(d) / size
            same = sum(1 for v in d if v * avg > 0)
            low = min(min(elev[at(r, c)], elev[at(r, c + 1)]) for r in range(size))
            mags = sorted(abs(v) for v in d)
            if abs(avg) >= 30 and same >= 0.85 * size and mean_abs[c] >= 8 * max(ref, 0.5) \
                    and low > -20 and mags[size // 10] > 0.3 * mean_abs[c]:  # land, and steady along the line
                good.append((c, avg))
        k = 0
        while k < len(good):
            c, avg = good[k]
            if k + 1 < len(good) and good[k + 1][0] - c <= 4 and good[k + 1][1] * avg < 0:
                c2 = good[k + 1][0]
                for r in range(size):  # line artifact: interpolate pixels c+1..c2 from c and c2+1
                    a, b = elev[at(r, c)], elev[at(r, c2 + 1)]
                    n = c2 + 1 - c
                    for q in range(1, n):
                        elev[at(r, c + q)] = a + (b - a) * q / float(n)
                fixed += 1
                k += 2
                continue
            if 2 <= c <= size - 4:
                for r in range(size):
                    base = (diffs[c - 2][r] + diffs[c + 2][r]) / 2.0 if (c - 2) in diffs and (c + 2) in diffs \
                        else 0.0
                    excess = diffs[c][r] - base
                    left = min(ramp, c + 1)
                    right = min(ramp, size - 1 - c)
                    for q in range(left):     # move each side half way towards the other
                        elev[at(r, c - q)] += excess / 2.0 * (1 - q / float(left))
                    for q in range(right):
                        elev[at(r, c + 1 + q)] -= excess / 2.0 * (1 - q / float(right))
                fixed += 1
            k += 1
    return fixed


def _fix_blocks(a, nx, ny, cliff, max_cells=None):
    """Fill patches that stand above (or sink below) their surroundings behind a cliff steeper
    than any real terrain (`cliff` m between neighbouring cells) on at least 70% of their rim.
    Returns the number of cells filled."""
    n = nx * ny
    max_cells = max_cells or max(400, n // 20)
    seeds = []
    for i in range(ny):
        base = i * nx
        for j in range(nx):
            k = base + j
            v = a[k]
            if j + 1 < nx and abs(a[k + 1] - v) > cliff:
                seeds.append((k, k + 1) if v > a[k + 1] else (k + 1, k))
            if i + 1 < ny and abs(a[k + nx] - v) > cliff:
                seeds.append((k, k + nx) if v > a[k + nx] else (k + nx, k))
    if not seeds:
        return 0
    filled = 0
    done = bytearray(n)
    for sign in (1, -1):
        for hi, lo in seeds:
            start, other = (hi, lo) if sign == 1 else (lo, hi)
            if done[start]:
                continue
            level = a[other] + sign * cliff / 2.0
            region, stack = {start}, [start]
            while stack and len(region) <= max_cells:
                q = stack.pop()
                for nb in _nbrs4(q, nx, ny):
                    if nb not in region and (a[nb] - level) * sign > 0:
                        region.add(nb)
                        stack.append(nb)
            for q in region:
                done[q] = 1
            if len(region) > max_cells:
                continue
            rim = cliffs = 0
            for q in region:
                for nb in _nbrs4(q, nx, ny):
                    if nb not in region:
                        rim += 1
                        if (a[q] - a[nb]) * sign > cliff * 0.75:
                            cliffs += 1
            if rim and cliffs >= 0.7 * rim:
                _fill_from_rim(a, nx, ny, region)
                filled += len(region)
    return filled


def seam_report(tiles, keys, zoom):
    """Count tile edges where the elevation steps much more across the seam than next to it.

    Some Terrarium tiles (seen near 180 degrees in Fiji) are internally smooth but do not
    match their neighbours, which draws walls of contours along tile edges.
    tiles: {wrapped key: flat 256x256 list}; keys: unwrapped (tx, ty) of one mosaic.
    Returns (bad, total)."""
    nt = 2 ** zoom
    have = set(keys)
    bad = total = 0
    for tx, ty in keys:
        a = tiles.get((tx % nt, ty))
        for dx, dy in ((1, 0), (0, 1)):
            if (tx + dx, ty + dy) not in have:
                continue
            b = tiles.get(((tx + dx) % nt, ty + dy))
            if a is None or b is None:
                continue
            jump = inner = 0.0
            for r in range(0, 256, 4):
                if dx:
                    e1, e0, f0, f1 = a[r * 256 + 254], a[r * 256 + 255], b[r * 256], b[r * 256 + 1]
                else:
                    e1, e0, f0, f1 = a[254 * 256 + r], a[255 * 256 + r], b[r], b[256 + r]
                jump += abs(f0 - e0)
                inner += abs(e0 - e1) + abs(f1 - f0)
            jump /= 64.0
            inner /= 128.0
            total += 1
            if jump > max(15.0, 6.0 * inner):
                bad += 1
    return bad, total


def smooth(rows, passes=1):
    """Separable 1-2-1 blur (edges clamped). Smooths contours without moving them much."""
    ny, nx = len(rows), len(rows[0])
    for _ in range(passes):
        tmp = []
        for r in rows:
            out = [0.0] * nx
            for j in range(nx):
                a = r[j - 1] if j > 0 else r[j]
                b = r[j + 1] if j < nx - 1 else r[j]
                out[j] = (a + 2 * r[j] + b) * 0.25
            tmp.append(out)
        rows = []
        for i in range(ny):
            up = tmp[i - 1] if i > 0 else tmp[i]
            dn = tmp[i + 1] if i < ny - 1 else tmp[i]
            mid = tmp[i]
            rows.append([(up[j] + 2 * mid[j] + dn[j]) * 0.25 for j in range(nx)])
    return rows


def slope_stats(rows, step):
    """(min, max, 95th-percentile slope as rise/run) of a grid."""
    ny, nx = len(rows), len(rows[0])
    lo = min(min(r) for r in rows)
    hi = max(max(r) for r in rows)
    slopes = []
    stride = max(1, int(math.sqrt(nx * ny / 40000)))
    for i in range(1, ny - 1, stride):
        up, mid, dn = rows[i - 1], rows[i], rows[i + 1]
        for j in range(1, nx - 1, stride):
            gx = (mid[j + 1] - mid[j - 1]) / (2 * step)
            gy = (up[j] - dn[j]) / (2 * step)
            slopes.append(math.hypot(gx, gy))
    slopes.sort()
    p95 = slopes[int(0.95 * (len(slopes) - 1))] if slopes else 0.0
    return lo, hi, p95


def hillshade(rows, step, azimuth=315.0, altitude=45.0, strength=0.55, z_factor=1.0):
    """Shaded relief as bytes of RGB (row 0 = north). Flat ground renders as near-white
    paper; slopes away from the light are darkened by up to `strength`."""
    ny, nx = len(rows), len(rows[0])
    az = math.radians(azimuth)
    alt = math.radians(altitude)
    lx, ly, lz = math.sin(az) * math.cos(alt), math.cos(az) * math.cos(alt), math.sin(alt)
    flat = lz
    out = bytearray(nx * ny * 3)
    k = 0
    inv = z_factor / (8.0 * step)
    # warm gray shadow color (multiplied toward this from white)
    sr, sg, sb = 0.42, 0.40, 0.38
    for i in range(ny):
        up = rows[i - 1] if i > 0 else rows[i]
        mid = rows[i]
        dn = rows[i + 1] if i < ny - 1 else rows[i]
        for j in range(nx):
            jl = j - 1 if j > 0 else j
            jr = j + 1 if j < nx - 1 else j
            # Horn's method; +x east, +y north (row above is north)
            dzdx = ((up[jr] + 2 * mid[jr] + dn[jr]) - (up[jl] + 2 * mid[jl] + dn[jl])) * inv
            dzdy = ((up[jl] + 2 * up[j] + up[jr]) - (dn[jl] + 2 * dn[j] + dn[jr])) * inv
            norm = math.sqrt(dzdx * dzdx + dzdy * dzdy + 1.0)
            s = (-dzdx * lx - dzdy * ly + lz) / norm
            d = (flat - s) * strength / flat
            if d < 0:  # sunlit slopes stay paper white
                d = 0.0
            elif d > 1:
                d = 1.0
            out[k] = int(255 * (1 - d * (1 - sr)) + 0.5)
            out[k + 1] = int(255 * (1 - d * (1 - sg)) + 0.5)
            out[k + 2] = int(255 * (1 - d * (1 - sb)) + 0.5)
            k += 3
    return bytes(out)
