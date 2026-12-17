"""Paper sizes, map frames, scale choice and multi-page tiling (all math, no I/O)."""
import math

PT_PER_M = 72 / 0.0254          # points per meter of paper
PAPER = {"letter": (612.0, 792.0), "a4": (595.276, 841.890)}
STANDARD_SCALES = (24000, 25000, 50000, 62500, 100000)
SCALE_FAMILY = {"ft": (24000, 62500, 100000), "m": (25000, 50000, 100000)}

OUTER_MARGIN = 0.4 * 72         # printers need ~0.25 in; 0.4 in is safe everywhere
LABEL_BAND = 13.0               # room for grid labels outside the neatline
PANEL_HEIGHT = 132.0            # bottom panel: title, scale bars, legend, notes
HARD_MAX_SHEETS = 30            # never make more pages than this in one run
MAX_CANDIDATE_SHEETS = 5000     # sheet grid size checked before any per-point work


class TooBig(ValueError):
    """The requested map would need too many sheets or tiles."""


def page_size(paper, orientation):
    w, h = PAPER[paper]
    return (h, w) if orientation == "landscape" else (w, h)


def frame_box(paper, orientation):
    """Map frame (neatline) on the page: (x0, y0, width, height) in points."""
    w, h = page_size(paper, orientation)
    x0 = OUTER_MARGIN + LABEL_BAND
    y0 = OUTER_MARGIN + PANEL_HEIGHT + LABEL_BAND
    return x0, y0, w - 2 * x0, h - OUTER_MARGIN - LABEL_BAND - y0


def ground_m(points, scale):
    """Ground meters covered by a length on paper (points) at a scale."""
    return points / PT_PER_M * scale


def frame_ground(paper, orientation, scale):
    _, _, fw, fh = frame_box(paper, orientation)
    return ground_m(fw, scale), ground_m(fh, scale)


def parse_scale(text):
    """'24000', '1:24000', '1:24,000', '24k' -> 24000."""
    t = str(text).strip().lower().replace(",", "").replace(" ", "")
    if t.startswith("1:"):
        t = t[2:]
    mult = 1
    if t.endswith("k"):
        t, mult = t[:-1], 1000
    try:
        v = int(round(float(t) * mult))
    except ValueError:
        raise ValueError("cannot read scale %r; use e.g. 1:24000" % text)
    if not 1000 <= v <= 1000000:
        raise ValueError("scale 1:%d is out of range (1:1,000 to 1:1,000,000)" % v)
    return v


def fits(bw, bh, paper, orientation, scale):
    gw, gh = frame_ground(paper, orientation, scale)
    return bw <= gw and bh <= gh


def choose_orientation(bw, bh, paper, scale):
    """Orientation where the area fits with the most balanced slack, or None."""
    best = None
    for o in ("portrait", "landscape"):
        gw, gh = frame_ground(paper, o, scale)
        if bw <= gw and bh <= gh:
            slack = min((gw - bw) / gw, (gh - bh) / gh)
            if best is None or slack > best[0] + 1e-9:
                best = (slack, o)
    return best[1] if best else None


class Sheet:
    def __init__(self, e0, n0, e1, n1, row=0, col=0):
        self.e0, self.n0, self.e1, self.n1 = e0, n0, e1, n1
        self.row, self.col = row, col
        self.number = 0
        self.neighbors = {}

    def contains(self, e, n, margin=0.0):
        return self.e0 + margin <= e <= self.e1 - margin and self.n0 + margin <= n <= self.n1 - margin

    def __repr__(self):
        return "Sheet(%d r%d c%d %.0f,%.0f-%.0f,%.0f)" % (self.number, self.row, self.col,
                                                          self.e0, self.n0, self.e1, self.n1)


def tile_area(bbox, gw, gh, overlap, points=None):
    """Cover bbox (e0, n0, e1, n1) with frames gw x gh meters overlapping by `overlap` m.

    The grid is centered on the bbox. With `points` (route points in UTM), frames that
    contain none of them are dropped. Returns sheets numbered in route order (by the
    first point that falls in them) or row-major without points.
    """
    e0, n0, e1, n1 = bbox
    bw, bh = e1 - e0, n1 - n0
    if overlap >= min(gw, gh) / 2:
        raise ValueError("overlap is too large for the page")

    def count(b, g):
        return 1 if b <= g else int(math.ceil((b - overlap) / (g - overlap) - 1e-9))

    nx, ny = count(bw, gw), count(bh, gh)
    if nx * ny > MAX_CANDIDATE_SHEETS:
        raise TooBig("the area is %.0f x %.0f km, which would need a grid of %d x %d pages at this scale"
                     % (bw / 1000, bh / 1000, nx, ny))
    tw = nx * gw - (nx - 1) * overlap
    th = ny * gh - (ny - 1) * overlap
    left = (e0 + e1) / 2 - tw / 2
    top = (n0 + n1) / 2 + th / 2
    sx, sy = gw - overlap, gh - overlap
    grid = {}
    for r in range(ny):
        for c in range(nx):
            se0 = left + c * sx
            sn1 = top - r * sy
            grid[(r, c)] = Sheet(se0, sn1 - gh, se0 + gw, sn1, r, c)
    sheets = list(grid.values())
    if points:
        # O(points): each point can only fall in the one or two columns/rows that overlap it
        first = {}
        for k, (e, n) in enumerate(points):
            c_lo = max(0, int(math.ceil((e - left - gw) / sx - 1e-9)))
            c_hi = min(nx - 1, int(math.floor((e - left) / sx + 1e-9)))
            r_lo = max(0, int(math.ceil((top - n - gh) / sy - 1e-9)))
            r_hi = min(ny - 1, int(math.floor((top - n) / sy + 1e-9)))
            for r in range(r_lo, r_hi + 1):
                for c in range(c_lo, c_hi + 1):
                    if (r, c) not in first and grid[(r, c)].contains(e, n):
                        first[(r, c)] = k
        sheets = [s for s in sheets if (s.row, s.col) in first]
        sheets.sort(key=lambda s: (first[(s.row, s.col)], s.row, s.col))
    for i, s in enumerate(sheets, start=1):
        s.number = i
    pos = {(s.row, s.col): s.number for s in sheets}
    for s in sheets:
        for name, (dr, dc) in (("north", (-1, 0)), ("south", (1, 0)), ("west", (0, -1)), ("east", (0, 1)),
                               ("north-west", (-1, -1)), ("north-east", (-1, 1)),
                               ("south-west", (1, -1)), ("south-east", (1, 1))):
            k = (s.row + dr, s.col + dc)
            if k in pos:
                s.neighbors[name] = pos[k]
    return sheets


def set_neighbors(sheets):
    """Neighbors of free-placed sheets: sheets that overlap or touch, named by direction."""
    names = ("east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east")
    for s in sheets:
        s.neighbors = {}
        best = {}
        for t in sheets:
            if t is s or t.e0 > s.e1 + 1 or t.e1 < s.e0 - 1 or t.n0 > s.n1 + 1 or t.n1 < s.n0 - 1:
                continue
            dx = (t.e0 + t.e1 - s.e0 - s.e1) / 2
            dy = (t.n0 + t.n1 - s.n0 - s.n1) / 2
            if dx == 0 and dy == 0:
                continue
            name = names[int(round(math.degrees(math.atan2(dy, dx)) / 45.0)) % 8]
            d = math.hypot(dx, dy)
            if name not in best or d < best[name][0]:
                best[name] = (d, t.number)
        for name in ("north", "south", "east", "west", "north-west", "north-east", "south-west", "south-east"):
            if name in best:
                s.neighbors[name] = best[name][1]


def cover_route(lines, gw, gh, overlap, margin, extras=()):
    """Place sheets gw x gh along polylines (UTM, densified) so every point is on a sheet at least
    `margin` m from its edge. Greedy: each new sheet takes the longest stretch of the route from
    the first uncovered point (backed up by `overlap` m so consecutive sheets share some track)
    that fits inside the sheet less its margins, centered on that stretch. Sheets are numbered in
    route order, and every sheet holds route. `extras` (waypoints) are pulled onto a sheet when
    they fit in its slack; they never get a sheet of their own."""
    iw, ih = gw - 2 * margin, gh - 2 * margin
    if iw <= 0 or ih <= 0:
        raise ValueError("the margin is too large for the page")
    sheets = []
    for line in lines:
        i = 0
        while i < len(line):
            e, n = line[i]
            if any(sh.contains(e, n, margin * 0.999) for sh in sheets):
                i += 1
                continue
            start, back = i, 0.0
            while start > 0 and back < overlap:
                a, b = line[start - 1], line[start]
                back += math.hypot(b[0] - a[0], b[1] - a[1])
                start -= 1
            x0 = x1 = line[start][0]
            y0 = y1 = line[start][1]
            j = start
            while j + 1 < len(line):
                qe, qn = line[j + 1]
                nx0, nx1, ny0, ny1 = min(x0, qe), max(x1, qe), min(y0, qn), max(y1, qn)
                if nx1 - nx0 > iw or ny1 - ny0 > ih:
                    if j < i:  # the backed-up stretch itself does not fit: restart at the uncovered point
                        x0 = x1 = e
                        y0 = y1 = n
                        j = i
                        continue
                    break
                x0, x1, y0, y1 = nx0, nx1, ny0, ny1
                j += 1
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            for qe, qn in sorted(extras, key=lambda q: math.hypot(q[0] - mx, q[1] - my)):
                if any(sh.contains(qe, qn, margin * 0.999) for sh in sheets):
                    continue
                nx0, nx1, ny0, ny1 = min(x0, qe), max(x1, qe), min(y0, qn), max(y1, qn)
                if nx1 - nx0 <= iw and ny1 - ny0 <= ih:
                    x0, x1, y0, y1 = nx0, nx1, ny0, ny1
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            sh = Sheet(cx - gw / 2, cy - gh / 2, cx + gw / 2, cy + gh / 2)
            sheets.append(sh)
            if len(sheets) > MAX_CANDIDATE_SHEETS:
                raise TooBig("the route would need more than %d pages at this scale" % MAX_CANDIDATE_SHEETS)
            i = max(i, j) + 1
    for k, sh in enumerate(sheets, start=1):
        sh.number = k
    set_neighbors(sheets)
    return sheets


def best_cover(lines, gw, gh, overlap, margin, extras=()):
    """cover_route tried forwards, backwards and, for a loop, from several starting points;
    the fewest sheets win. Sheets are then numbered in the order the route reaches them."""
    tries = [lines, [ln[::-1] for ln in lines[::-1]]]
    if len(lines) == 1 and len(lines[0]) > 12:
        ln = lines[0]
        length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(ln, ln[1:]))
        if math.hypot(ln[0][0] - ln[-1][0], ln[0][1] - ln[-1][1]) < max(500.0, 0.05 * length):
            for k in range(1, 6):  # a loop: start the greedy cover elsewhere
                cut = len(ln) * k // 6
                tries.append([ln[cut:] + ln[:cut]])
    best = None
    for t in tries:
        sh = cover_route(t, gw, gh, overlap, margin, extras)
        if best is None or len(sh) < len(best):
            best = sh
    first = {}
    for k, p in enumerate(q for ln in lines for q in ln):
        for sh in best:
            if id(sh) not in first and sh.contains(p[0], p[1]):
                first[id(sh)] = k
    best.sort(key=lambda sh: first.get(id(sh), 1 << 60))
    for k, sh in enumerate(best, start=1):
        sh.number = k
    set_neighbors(best)
    return best


class Layout:
    def __init__(self, scale, paper, orientation, sheets, auto_scale):
        self.scale, self.paper, self.orientation = scale, paper, orientation
        self.sheets, self.auto_scale = sheets, auto_scale
        self.notes = []

    def describe(self):
        return {"scale": "1:{:,}".format(self.scale), "paper": self.paper,
                "orientation": self.orientation, "sheets": len(self.sheets),
                "scale_chosen_automatically": self.auto_scale}


# Scales tried for a --center area that does not fit one page at 1:24,000 / 1:25,000.
AREA_SCALES = {"ft": (24000, 31680, 50000, 62500, 100000), "m": (25000, 40000, 50000, 100000)}
# Coarser scales offered when a job needs too many sheets.
SUGGEST_SCALES = {"ft": (24000, 31680, 62500, 100000, 150000, 200000, 250000),
                  "m": (25000, 50000, 100000, 150000, 200000, 250000)}


def _bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def plan(bbox, units="ft", paper="letter", scale=None, orientation=None, pad_mm=10.0,
         overlap_mm=12.0, max_pages=8, points=None, pad=True, lines=None, wpts=None):
    """Pick scale, orientation and sheets.

    Route mode (lines: densified UTM polylines; wpts: waypoint UTM points): one page if the
    route and its nearby waypoints fit at the scale, otherwise sheets placed along the route
    (cover_route). Waypoint-only mode (points, no lines): one page or a grid of sheets holding
    the points. Area mode (pad=False, bbox = requested area): one page at the most detailed
    scale that covers the area. Returns a Layout.
    """
    if not 1 <= max_pages <= HARD_MAX_SHEETS:
        raise ValueError("--max-pages must be between 1 and %d" % HARD_MAX_SHEETS)
    lines = [ln for ln in (lines or []) if ln]
    wpts = list(wpts or [])
    near = []
    if lines:
        r = _bbox([p for ln in lines for p in ln])
        diag = math.hypot(r[2] - r[0], r[3] - r[1])
        near_d = max(2000.0, 0.25 * diag)

        def dist_to_route(p):
            return min(math.hypot(p[0] - q[0], p[1] - q[1]) for ln in lines for q in ln[::4] + [ln[-1]])
        near = [w for w in wpts if dist_to_route(w) <= near_d]
        bbox = _bbox([p for ln in lines for p in ln] + near)
    e0, n0, e1, n1 = bbox
    if e1 - e0 < 1:
        e0, e1 = e0 - 0.5, e1 + 0.5
    if n1 - n0 < 1:
        n0, n1 = n0 - 0.5, n1 + 0.5

    def padded(s):
        p = (pad_mm / 1000.0 * s) if pad else 0.0
        return (e0 - p, n0 - p, e1 + p, n1 + p)

    def one_page(s):
        b = padded(s)
        bw, bh = b[2] - b[0], b[3] - b[1]
        o = orientation if (orientation and fits(bw, bh, paper, orientation, s)) else \
            (None if orientation else choose_orientation(bw, bh, paper, s))
        if not o:
            return None
        gw, gh = frame_ground(paper, o, s)
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return Layout(s, paper, o, [_one(cx, cy, gw, gh)], scale is None)

    def try_scale(s):
        lay1 = one_page(s)
        if lay1:
            return lay1
        best = None
        for o2 in ([orientation] if orientation else ["portrait", "landscape"]):
            gw, gh = frame_ground(paper, o2, s)
            ov = overlap_mm / 1000.0 * s
            if lines:
                sheets = best_cover(lines, gw, gh, ov, pad_mm / 1000.0 * s, near)
                if len(sheets) > 2:  # compact routes (loops) can need fewer sheets on a plain grid
                    grid = tile_area(padded(s), gw, gh, ov, [p for ln in lines for p in ln])
                    if len(grid) < len(sheets):
                        sheets = grid
            else:
                sheets = tile_area(padded(s), gw, gh, ov, points if pad else None)
            if best is None or len(sheets) < len(best.sheets):
                best = Layout(s, paper, o2, sheets, scale is None)
        return best

    size = "%.1f x %.1f km" % ((e1 - e0) / 1000, (n1 - n0) / 1000)

    def count(s):
        try:
            return len(try_scale(s).sheets)
        except TooBig:
            return None

    def too_big(s, n):
        tips = []
        k = count(s) if n is None else n
        if isinstance(k, int) and max_pages < k <= HARD_MAX_SHEETS:
            tips.append("--max-pages %d (makes %d sheets at 1:{:,})".format(s) % (k, k))
        for cand in SUGGEST_SCALES.get(units, SUGGEST_SCALES["m"]):
            if cand > s:
                c = count(cand)
                if c is not None and c <= max_pages:
                    tips.append("--scale 1:{:,} ({} sheet{})".format(cand, c, "" if c == 1 else "s"))
                    break
        tips.append("split the route into sections and make one map per section")
        what = ("%d sheets" % k) if isinstance(k, int) else ("far more than %d sheets" % HARD_MAX_SHEETS)
        return TooBig("the map area (%s) needs %s at 1:{:,}, more than --max-pages %d. Try %s."
                      .format(s) % (size, what, max_pages, "; or ".join(tips)))

    if scale:
        try:
            lay = try_scale(scale)
        except TooBig:
            raise too_big(scale, "far")
        if len(lay.sheets) > max_pages:
            raise too_big(scale, len(lay.sheets))
        return lay
    family = SCALE_FAMILY[units]
    if not pad:  # area mode: one page at the most detailed scale that covers the requested area
        for s in AREA_SCALES[units]:
            lay1 = one_page(s)
            if lay1:
                gw, gh = frame_ground(paper, lay1.orientation, s)
                if gw > 1.3 * (e1 - e0) and gh > 1.3 * (n1 - n0) or gw > 1.6 * (e1 - e0) or gh > 1.6 * (n1 - n0):
                    lay1.notes.append("the page covers %.1f x %.1f km at 1:{:,}, more than the %s asked for "
                                      "(the most detailed scale at which the area fits on one page)"
                                      .format(s) % (gw / 1000, gh / 1000, size))
                return lay1
    tried = []
    for s in family:  # one page at the most detailed scale that fits
        try:
            lay = try_scale(s)
        except TooBig:
            continue
        tried.append(lay)
        if len(lay.sheets) == 1:
            return lay
    for lay in tried:  # otherwise the most detailed scale within max_pages
        if len(lay.sheets) <= max_pages:
            return lay
    s = family[-1]
    n = len(tried[-1].sheets) if tried and tried[-1].scale == s else "far"
    raise too_big(s, n)


def _one(cx, cy, gw, gh):
    s = Sheet(cx - gw / 2, cy - gh / 2, cx + gw / 2, cy + gh / 2)
    s.number = 1
    return s


def nice_step(target):
    """1, 2, 5 x 10^k at or just above target."""
    if target <= 0:
        return 1.0
    k = 10 ** math.floor(math.log10(target))
    for m in (1, 2, 5, 10):
        if m * k >= target - 1e-12:
            return m * k
    return 10 * k
