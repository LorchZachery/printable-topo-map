"""Read GPX (tracks, routes, waypoints), KML (LineString, gx:Track, Point) and GeoJSON.

Returns a Route: lines (each a list of (lat, lon) with a name) and waypoints.
Standard library only; namespaces are ignored so GPX 1.0/1.1 and KML 2.2 all work.
"""
import json
import math
import os
import re
import xml.etree.ElementTree as ET

MAX_JUMP_M = 50000.0   # a step longer than this inside one line is a GPS glitch or a merged file


class RouteError(ValueError):
    pass


class Route:
    def __init__(self, name="", lines=None, waypoints=None):
        self.name = name
        self.lines = lines or []          # list of {"name": str, "points": [(lat, lon), ...]}
        self.waypoints = waypoints or []  # list of {"name": str, "lat": float, "lon": float}

    def all_points(self):
        pts = [p for ln in self.lines for p in ln["points"]]
        pts += [(w["lat"], w["lon"]) for w in self.waypoints]
        return pts

    def is_empty(self):
        return not self.all_points()


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _child_text(el, name):
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def _iter(el, name):
    for c in el.iter():
        if _local(c.tag) == name:
            yield c


def _valid(lat, lon):
    return -90 <= lat <= 90 and -180 <= lon <= 180


def _pt(el):
    try:
        lat, lon = float(el.get("lat")), float(el.get("lon"))
    except (TypeError, ValueError):
        return None
    return (lat, lon) if _valid(lat, lon) else None


def parse_gpx(root):
    r = Route()
    meta = _child(root, "metadata")
    if meta is not None:
        r.name = _child_text(meta, "name")
    for trk in _iter(root, "trk"):
        name = _child_text(trk, "name")
        segs = [s for s in trk if _local(s.tag) == "trkseg"]
        for i, seg in enumerate(segs):
            pts = [p for p in (_pt(x) for x in seg if _local(x.tag) == "trkpt") if p]
            if pts:
                r.lines.append({"name": name, "points": pts, "track": id(trk), "segment": i})
    for rte in _iter(root, "rte"):
        pts = [p for p in (_pt(x) for x in rte if _local(x.tag) == "rtept") if p]
        if pts:
            r.lines.append({"name": _child_text(rte, "name"), "points": pts, "track": id(rte)})
    for w in _iter(root, "wpt"):
        p = _pt(w)
        if p:
            r.waypoints.append({"name": _child_text(w, "name"), "lat": p[0], "lon": p[1]})
    if not r.name and r.lines:
        r.name = r.lines[0]["name"]
    return r


def _kml_coords(text):
    pts = []
    for tok in (text or "").split():
        parts = tok.split(",")
        if len(parts) < 2:
            continue
        try:
            lon, lat = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        if _valid(lat, lon):
            pts.append((lat, lon))
    return pts


def parse_kml(root):
    r = Route()
    doc = _child(root, "Document")
    if doc is not None:
        r.name = _child_text(doc, "name")
    for pm in _iter(root, "Placemark"):
        name = _child_text(pm, "name")
        for ls in _iter(pm, "LineString"):
            pts = _kml_coords(_child_text(ls, "coordinates"))
            if pts:
                r.lines.append({"name": name, "points": pts, "track": id(ls)})
        for ring in _iter(pm, "LinearRing"):
            pts = _kml_coords(_child_text(ring, "coordinates"))
            if pts:
                r.lines.append({"name": name, "points": pts, "track": id(ring)})
        for tr in _iter(pm, "Track"):  # gx:Track
            pts = []
            for c in tr:
                if _local(c.tag) == "coord" and c.text:
                    parts = c.text.split()
                    try:
                        lon, lat = float(parts[0]), float(parts[1])
                    except (IndexError, ValueError):
                        continue
                    if _valid(lat, lon):
                        pts.append((lat, lon))
            if pts:
                r.lines.append({"name": name, "points": pts, "track": id(tr)})
        for pt in _iter(pm, "Point"):
            pts = _kml_coords(_child_text(pt, "coordinates"))
            if pts:
                r.waypoints.append({"name": name, "lat": pts[0][0], "lon": pts[0][1]})
    if not r.name and r.lines:
        r.name = r.lines[0]["name"]
    return r


def _gj_name(props):
    props = props or {}
    for k in ("name", "title", "Name", "NAME"):
        if props.get(k):
            return str(props[k])
    return ""


def _gj_pts(coords):
    pts = []
    for c in coords or []:
        try:
            lon, lat = float(c[0]), float(c[1])
        except (TypeError, ValueError, IndexError):
            continue
        if _valid(lat, lon):
            pts.append((lat, lon))
    return pts


def parse_geojson(data):
    r = Route()
    if isinstance(data, dict) and isinstance(data.get("name"), str):
        r.name = data["name"]

    def geom(g, name):
        if not isinstance(g, dict):
            return
        t = g.get("type")
        c = g.get("coordinates")
        if t == "Point":
            p = _gj_pts([c])
            if p:
                r.waypoints.append({"name": name, "lat": p[0][0], "lon": p[0][1]})
        elif t == "MultiPoint":
            for p in _gj_pts(c):
                r.waypoints.append({"name": name, "lat": p[0], "lon": p[1]})
        elif t == "LineString":
            p = _gj_pts(c)
            if p:
                r.lines.append({"name": name, "points": p, "track": id(g)})
        elif t in ("MultiLineString", "Polygon"):
            for part in c or []:
                p = _gj_pts(part)
                if p:
                    r.lines.append({"name": name, "points": p, "track": id(g)})
        elif t == "MultiPolygon":
            for poly in c or []:
                for part in poly or []:
                    p = _gj_pts(part)
                    if p:
                        r.lines.append({"name": name, "points": p, "track": id(part)})
        elif t == "GeometryCollection":
            for sub in g.get("geometries") or []:
                geom(sub, name)

    def obj(o):
        if not isinstance(o, dict):
            return
        t = o.get("type")
        if t == "FeatureCollection":
            for f in o.get("features") or []:
                obj(f)
        elif t == "Feature":
            geom(o.get("geometry"), _gj_name(o.get("properties")))
        else:
            geom(o, "")

    obj(data)
    if not r.name and r.lines:
        r.name = r.lines[0]["name"]
    return r


def load_route(path):
    """Read a route file; format by extension, then by content sniffing."""
    if not os.path.isfile(path):
        raise RouteError("file not found: %s" % path)
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8-sig", errors="replace").lstrip()
    ext = os.path.splitext(path)[1].lower()
    if ext in (".json", ".geojson") or text.startswith("{"):
        try:
            route = parse_geojson(json.loads(text))
        except json.JSONDecodeError as e:
            raise RouteError("not valid GeoJSON: %s" % e)
    else:
        if ext == ".kmz":
            raise RouteError("KMZ is a zip file: unzip it and pass the doc.kml inside")
        head = text[:4096].upper()
        if "<!DOCTYPE" in head and "<!ENTITY" in text.upper():
            raise RouteError("refusing to read %s: it declares XML entities (DOCTYPE with ENTITY), which GPX "
                             "and KML files never need; re-export the file from your app" % path)
        try:
            root = ET.fromstring(text.encode("utf-8"))
        except ET.ParseError as e:
            raise RouteError("not valid XML (GPX/KML): %s" % e)
        kind = _local(root.tag).lower()
        if kind == "gpx":
            route = parse_gpx(root)
        elif kind == "kml":
            route = parse_kml(root)
        else:
            raise RouteError("unrecognized file: root element <%s>; expected gpx, kml or GeoJSON" % kind)
    if route.is_empty():
        raise RouteError("no track, route, line or waypoint with valid coordinates in %s" % path)
    if route.name and FILE_EXT.search(route.name):
        # a document named after its file ("Hike 2013-10-13.kml"): a single named line says it better
        named = {ln["name"] for ln in route.lines if ln.get("name")}
        if len(named) == 1:
            route.name = named.pop()
    if not route.name:
        route.name = os.path.splitext(os.path.basename(path))[0].replace("_", " ").replace("-", " ").title()
    route.name = pretty_name(route.name)
    return route


FILE_EXT = re.compile(r"\.(gpx|kml|kmz|geojson|json|fit|tcx)$", re.I)


SHOUTED_WORDS = {"ROUTE", "TRACK", "TRAIL", "LOOP", "HIKE", "WALK", "RIDE", "PATH", "STAGE", "PART",
                 "FINAL", "NORTH", "SOUTH", "EAST", "WEST", "SUMMIT", "PEAK", "LAKE", "MOUNT",
                 "MOUNTAIN", "RIDGE", "PASS", "CREEK", "RIVER", "TOUR", "DAYS", "TRAVERSE", "CIRCUIT"}


def pretty_name(name):
    """Readable title from a name that may be a file name: 'Mont_Buet_ROUTE' -> 'Mont Buet Route',
    'Hudson Highlands 2013-10-13.kml' -> 'Hudson Highlands 2013-10-13'. Acronyms and
    words with digits (TMB, RMNP, GR20) are kept as they are."""
    name = FILE_EXT.sub("", (name or "").strip())
    if "_" in name and " " not in name.strip("_"):
        name = name.replace("_", " ")
    name = re.sub(r"\s+", " ", name).strip()
    if any(ch.islower() for ch in name):
        # Only generic words that apps shout in file names ('ROUTE', 'TRACK'); acronyms such as
        # RMNP or USGS stay as written.
        name = " ".join(w.capitalize() if w.upper() in SHOUTED_WORDS and w.isupper() else w
                        for w in name.split(" "))
    return name


def _dist_m(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(h)))


def clean_route(route, max_jump_m=MAX_JUMP_M):
    """Drop obvious outliers in place and return notes (list of str).

    - points at exactly 0,0 ("null island", a common GPS/app glitch) are dropped;
    - a single point more than max_jump_m from both neighbors is dropped as a spike;
    - a line that still jumps more than max_jump_m between consecutive points is refused
      (RouteError): it is several routes merged together or badly broken.
    """
    notes = []
    nulls = 0
    spikes = 0
    for ln in route.lines:
        pts = [p for p in ln["points"] if not (p[0] == 0 and p[1] == 0)]
        nulls += len(ln["points"]) - len(pts)
        changed = True
        while changed and len(pts) > 2:
            changed = False
            keep = [pts[0]]
            for i in range(1, len(pts)):
                nxt = pts[i + 1] if i + 1 < len(pts) else None
                far_prev = _dist_m(keep[-1], pts[i]) > max_jump_m
                far_next = nxt is None or _dist_m(pts[i], nxt) > max_jump_m
                near_skip = nxt is None or _dist_m(keep[-1], nxt) <= max_jump_m
                if far_prev and far_next and near_skip:
                    spikes += 1
                    changed = True
                    continue
                keep.append(pts[i])
            # a spike as the very first point
            if len(keep) > 2 and _dist_m(keep[0], keep[1]) > max_jump_m and _dist_m(keep[1], keep[2]) <= max_jump_m:
                keep = keep[1:]
                spikes += 1
                changed = True
            pts = keep
        ln["points"] = pts
        for a, b in zip(pts, pts[1:]):
            d = _dist_m(a, b)
            if d > max_jump_m:
                raise RouteError(
                    "the line %r jumps %.0f km between two consecutive points (%.5f, %.5f -> %.5f, %.5f). "
                    "That is a merged or broken file, not one route: split it into separate files or "
                    "remove the stray points, then map each part." % (ln.get("name") or "track", d / 1000,
                                                                      a[0], a[1], b[0], b[1]))
    route.lines = [ln for ln in route.lines if ln["points"]]
    wpts = [w for w in route.waypoints if not (w["lat"] == 0 and w["lon"] == 0)]
    nulls += len(route.waypoints) - len(wpts)
    route.waypoints = wpts
    if nulls:
        notes.append("dropped %d point(s) at exactly 0,0 (a GPS or export glitch)" % nulls)
    if spikes:
        notes.append("dropped %d stray point(s) more than %d km from their neighbors" % (spikes, max_jump_m / 1000))
    if route.is_empty():
        raise RouteError("no usable points left after removing 0,0 and stray points")
    return notes
