"""Contour lines by marching squares, contour interval choice, line simplification.

Grid convention: rows[i][j], i = row (0 at the top), j = column. Output polylines are
lists of (x, y) = (column, row) in fractional grid units. A corner counts as "above"
a level when value >= level, so every crossing lies on an edge with one corner below
and one at/above, and each edge crossing point is shared by at most two cells.
"""
import math

FT = 0.3048

# Base contour interval per scale, (feet, meters). USGS 7.5-minute quads: 40 ft in
# mountains, 20 ft or less in gentle terrain; European 1:25k/1:50k: 10-20 m.
BASE_INTERVAL = {
    24000: (40, 20), 25000: (40, 20), 50000: (80, 20), 62500: (80, 25), 100000: (200, 50),
}
LADDER = {"ft": [5, 10, 20, 40, 80, 100, 200, 400], "m": [2, 5, 10, 20, 25, 50, 100, 200]}
MIN_SPACING_MM = 0.45   # steep-slope contour spacing on paper below which lines merge
MIN_LINES = 6           # fewer contours than this over the map's relief: step down


def base_interval(scale, units):
    """Base interval for a scale, interpolating for non-standard scales."""
    if scale in BASE_INTERVAL:
        return BASE_INTERVAL[scale][0 if units == "ft" else 1]
    keys = sorted(BASE_INTERVAL)
    best = min(keys, key=lambda k: abs(math.log(k / scale)))
    return BASE_INTERVAL[best][0 if units == "ft" else 1]


def choose_interval(scale, units, relief_m, p95_slope):
    """Pick a contour interval (in `units`) from scale and terrain.

    Starts at the scale's base interval, steps up while steep slopes would put lines
    closer than MIN_SPACING_MM on paper, and steps down (at most two rungs) while the
    map's relief would show fewer than MIN_LINES contours.
    Returns (interval, index_every).
    """
    ladder = LADDER[units]
    base = base_interval(scale, units)
    k = ladder.index(base) if base in ladder else min(range(len(ladder)), key=lambda i: abs(ladder[i] - base))
    to_m = FT if units == "ft" else 1.0

    def spacing_mm(iv):
        if p95_slope <= 0:
            return float("inf")
        return iv * to_m / p95_slope / scale * 1000.0

    while k + 1 < len(ladder) and spacing_mm(ladder[k]) < MIN_SPACING_MM:
        k += 1
    start = k
    while k > 0 and start - k < 2 and relief_m / (ladder[k] * to_m) < MIN_LINES \
            and spacing_mm(ladder[k - 1]) >= MIN_SPACING_MM:
        k -= 1
    iv = ladder[k]
    every = 4 if iv in (25, 250) else 5
    return iv, every


def levels(lo, hi, interval):
    """All contour levels (same units as lo/hi) strictly inside (lo, hi]."""
    first = math.floor(lo / interval) + 1
    last = math.floor(hi / interval)
    return [k * interval for k in range(first, last + 1)]


def marching_squares(rows, level_list):
    """Contours of a grid for many levels at once.

    Returns {level: [polyline, ...]} with polylines in (col, row) grid coordinates.
    Closed rings repeat their first point at the end.
    """
    ny, nx = len(rows), len(rows[0])
    if not level_list:
        return {}
    lv = sorted(level_list)
    # levels are usually evenly spaced; fall back to a scan otherwise
    even = len(lv) > 1 and all(abs((lv[i + 1] - lv[i]) - (lv[1] - lv[0])) < 1e-9 for i in range(len(lv) - 1))
    segs = {L: [] for L in lv}

    def lv_range(lo, hi):
        # levels L with lo < L <= hi
        if even:
            d = lv[1] - lv[0]
            a = max(0, int(math.floor((lo - lv[0]) / d)))       # one extra rung each side
            b = min(len(lv) - 1, int(math.floor((hi - lv[0]) / d)) + 1)  # guards float rounding
            return [lv[k] for k in range(a, b + 1) if lo < lv[k] <= hi]
        return [L for L in lv if lo < L <= hi]

    for i in range(ny - 1):
        r0, r1 = rows[i], rows[i + 1]
        for j in range(nx - 1):
            tl, tr, br, bl = r0[j], r0[j + 1], r1[j + 1], r1[j]
            lo = min(tl, tr, br, bl)
            hi = max(tl, tr, br, bl)
            if lo == hi:
                continue
            for L in lv_range(lo, hi):
                idx = (8 if tl >= L else 0) | (4 if tr >= L else 0) | (2 if br >= L else 0) | (1 if bl >= L else 0)
                if idx == 0 or idx == 15:
                    continue
                # edge keys: top ('h', i, j), bottom ('h', i+1, j), left ('v', i, j), right ('v', i, j+1)
                top, bottom = ("h", i, j), ("h", i + 1, j)
                left, right = ("v", i, j), ("v", i, j + 1)
                if idx in (1, 14):
                    pairs = [(left, bottom)]
                elif idx in (2, 13):
                    pairs = [(bottom, right)]
                elif idx in (3, 12):
                    pairs = [(left, right)]
                elif idx in (4, 11):
                    pairs = [(top, right)]
                elif idx in (6, 9):
                    pairs = [(top, bottom)]
                elif idx in (7, 8):
                    pairs = [(left, top)]
                else:  # saddles 5 (tr, bl above) and 10 (tl, br above)
                    center = (tl + tr + br + bl) / 4.0
                    if idx == 5:
                        pairs = [(left, top), (bottom, right)] if center >= L else [(top, right), (left, bottom)]
                    else:
                        pairs = [(top, right), (left, bottom)] if center >= L else [(left, top), (bottom, right)]
                segs[L].extend(pairs)

    def point(edge, L):
        kind, i, j = edge
        if kind == "h":
            a, b = rows[i][j], rows[i][j + 1]
            t = (L - a) / (b - a)
            return (j + t, float(i))
        a, b = rows[i][j], rows[i + 1][j]
        t = (L - a) / (b - a)
        return (float(j), i + t)

    out = {}
    for L, pairs in segs.items():
        if not pairs:
            continue
        adj = {}
        for a, b in pairs:
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
        used = set()
        lines = []

        def walk(start):
            path = [start]
            prev, cur = None, start
            while True:
                nxt = None
                for cand in adj[cur]:
                    key = (cur, cand) if cur < cand else (cand, cur)
                    if key not in used:
                        nxt = cand
                        used.add(key)
                        break
                if nxt is None:
                    break
                path.append(nxt)
                prev, cur = cur, nxt
                if cur == start:
                    break
            return path

        for e, nb in adj.items():  # open lines start at degree-1 ends (grid border)
            if len(nb) == 1:
                key = (e, nb[0]) if e < nb[0] else (nb[0], e)
                if key not in used:
                    lines.append(walk(e))
        for e, nb in adj.items():  # remaining closed rings
            for c in nb:
                key = (e, c) if e < c else (c, e)
                if key not in used:
                    lines.append(walk(e))
        out[L] = [[point(e, L) for e in ln] for ln in lines if len(ln) > 1]
    return out


def simplify(pts, tol):
    """Douglas-Peucker (iterative). Keeps first and last points."""
    n = len(pts)
    if n < 3:
        return list(pts)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    t2 = tol * tol
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        best, bi = -1.0, -1
        for k in range(a + 1, b):
            px, py = pts[k]
            if L2 == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / L2
                t = 0 if t < 0 else (1 if t > 1 else t)
                qx, qy = ax + t * dx - px, ay + t * dy - py
                d = qx * qx + qy * qy
            if d > best:
                best, bi = d, k
        if best > t2:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def polyline_length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
