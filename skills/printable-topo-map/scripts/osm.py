"""OpenStreetMap features from OpenFreeMap vector tiles (OpenMapTiles schema).

https://tiles.openfreemap.org/planet is a TileJSON that names the current tile set;
tiles are Mapbox Vector Tiles, zoom 0-14. Data (c) OpenStreetMap contributors (ODbL).
"""
import json
import math
from concurrent.futures import ThreadPoolExecutor

import geo
import mvt
from net import NetworkError, NotFound

TILEJSON_URL = "https://tiles.openfreemap.org/planet"
OSM_SOURCE = "Map features (c) OpenStreetMap contributors (ODbL), tiles from OpenFreeMap / OpenMapTiles"
MAX_ZOOM = 14

ROAD_MAJOR = {"motorway", "trunk", "primary", "secondary", "tertiary"}
ROAD_MINOR = {"minor", "service", "unclassified", "residential", "raceway", "busway"}
SKIP_TRANSPORT = {"ferry", "rail", "transit", "aerialway", "bus_guideway"}
PLACE_CLASSES = {"city", "town", "village", "hamlet", "locality", "isolated_dwelling"}


def feature_name(props):
    for k in ("name_en", "name:latin", "name_int", "name"):
        v = props.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def tile_range(south, west, north, east, zoom):
    """Tile x/y range for a bbox. west/east may run past 180 (east > 180 or west < -180) for areas
    that cross the antimeridian; x is then outside 0..2^z-1 and is wrapped only when fetching."""
    if east < west:  # given as wrapped values across 180: unwrap east
        east += 360.0
    x0, y0 = geo.mercator_px(north, west, zoom)
    x1, y1 = geo.mercator_px(south, east, zoom)
    n = 2 ** zoom
    return (int(x0 // 256), int(min(n - 1, y0 // 256)), int(x1 // 256), int(min(n - 1, y1 // 256)))


def tile_template(fetcher):
    data = fetcher.fetch(TILEJSON_URL, "openfreemap/tilejson.json", max_age=7 * 86400)
    try:
        tj = json.loads(data.decode("utf-8"))
        return tj["tiles"][0]
    except (ValueError, KeyError, IndexError, UnicodeDecodeError):
        raise NetworkError("unexpected TileJSON from %s" % TILEJSON_URL)


class Features:
    def __init__(self):
        self.wood, self.ice, self.water = [], [], []   # polygons: list of rings (UTM)
        self.water_class = []                          # OpenMapTiles class of each water polygon
        self.water_edges = []                          # polylines (lake/river-area outlines)
        self.waterways = []                            # (class, intermittent, pts)
        self.roads = []                                # (class, subclass, brunnel, pts)
        self.parks = []                                # (class, name, pts) boundary polylines
        self.road_names = []                           # (name, class, pts)
        self.waterway_names = []                       # (name, class, pts)
        self.water_names = []                          # (name, class, (E, N))
        self.peaks = []                                # (name, ele_m or None, class, (E, N))
        self.places = []                               # (name, class, (E, N))
        self.tiles = 0
        self.skipped = []                              # indexes of areas left out (tile cap)

    def counts(self):
        return {k: len(v) for k, v in self.__dict__.items() if isinstance(v, list)}


def _outline_parts(ring, extent):
    """Split a clipped polygon ring into polylines, dropping segments that lie in the
    tile buffer on one side (the neighboring tile draws those)."""
    out, cur = [], []
    for a, b in zip(ring, ring[1:]):
        outside = ((a[0] <= 0 and b[0] <= 0) or (a[0] >= extent and b[0] >= extent)
                   or (a[1] <= 0 and b[1] <= 0) or (a[1] >= extent and b[1] >= extent))
        if outside:
            if len(cur) > 1:
                out.append(cur)
            cur = []
        else:
            if not cur:
                cur = [a]
            cur.append(b)
    if len(cur) > 1:
        out.append(cur)
    return out


def add_tile(feats, layers, tx, ty, zoom, project):
    """Classify one decoded tile's features into `feats` (projected with project(lat, lon))."""
    n = float(2 ** zoom)

    def conv(pts, extent):
        out = []
        for x, y in pts:
            lon = (tx + x / extent) / n * 360.0 - 180.0
            lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (ty + y / extent) / n))))
            out.append(project(lat, lon))
        return out

    feats.tiles += 1
    for lname, layer in layers.items():
        ext = layer["extent"] or 4096
        for f in layer["features"]:
            p, g, t = f["props"], f["geometry"], f["type"]
            cls = p.get("class", "")
            if not g:
                continue
            if lname == "landcover" and t == 3 and cls in ("wood", "ice"):
                (feats.wood if cls == "wood" else feats.ice).append([conv(r, ext) for r in g])
            elif lname == "water" and t == 3:
                feats.water.append([conv(r, ext) for r in g])
                feats.water_class.append(cls)
                for r in g:
                    for part in _outline_parts(r, ext):
                        feats.water_edges.append(conv(part, ext))
            elif lname == "waterway" and t == 2:
                if p.get("brunnel") == "tunnel":  # culverts and underground channels are not drawn
                    continue
                inter = bool(p.get("intermittent"))
                for part in g:
                    feats.waterways.append((cls, inter, conv(part, ext)))
                name = feature_name(p)
                if name:
                    for part in g:
                        feats.waterway_names.append((name, cls, conv(part, ext)))
            elif lname == "transportation" and t == 2:
                if cls in SKIP_TRANSPORT:
                    continue
                for part in g:
                    feats.roads.append((cls, p.get("subclass", ""), p.get("brunnel", ""), conv(part, ext)))
            elif lname == "transportation_name" and t == 2:
                if cls in SKIP_TRANSPORT:
                    continue
                name = feature_name(p)
                if name:
                    for part in g:
                        feats.road_names.append((name, cls, conv(part, ext)))
            elif lname == "park" and t == 3:
                name = feature_name(p)
                for r in g:
                    for part in _outline_parts(r, ext):
                        feats.parks.append((cls, name, conv(part, ext)))
            elif lname == "water_name":
                name = feature_name(p)
                if name and g and g[0]:
                    feats.water_names.append((name, cls, conv([g[0][len(g[0]) // 2]], ext)[0]))
            elif lname == "mountain_peak" and t == 1:
                name = feature_name(p)
                ele = p.get("ele")
                ele = float(ele) if isinstance(ele, (int, float)) else None
                feats.peaks.append((name, ele, cls, conv([g[0][0]], ext)[0]))
            elif lname == "place" and t == 1 and cls in PLACE_CLASSES:
                name = feature_name(p)
                if name:
                    feats.places.append((name, cls, conv([g[0][0]], ext)[0]))
    return feats


def _dedupe_points(items, key_idx_name=0, tol=50.0):
    """Keep one item per name within tol meters (Euclidean, projected coordinates)."""
    out = []
    for it in items:
        name, pt = it[key_idx_name], it[-1]
        if any(o[key_idx_name] == name and math.hypot(o[-1][0] - pt[0], o[-1][1] - pt[1]) < tol
               for o in out):
            continue
        out.append(it)
    return out


MAX_TILES = 900   # whole job; a 1:25,000 sheet needs about 12-30 tiles at zoom 14


def dedupe_peaks(peaks, tol=1500.0):
    """One summit per name within tol meters (OSM often maps a peak as both a peak and a volcano
    node, or twice a few hundred meters apart); keeps the one with an elevation, then the highest."""
    order = sorted(peaks, key=lambda p: (p[1] is None, -(p[1] or 0)))
    out = []
    for p in order:
        name, pt = p[0], p[3]
        if name and any(o[0] and o[0].lower() == name.lower()
                        and math.hypot(o[3][0] - pt[0], o[3][1] - pt[1]) < tol for o in out):
            continue
        if any(math.hypot(o[3][0] - pt[0], o[3][1] - pt[1]) < 5 for o in out):  # same node twice
            continue
        out.append(p)
    return out


def fetch_features(fetcher, bbox, zoom, project, workers=8, name_spacing_m=3000.0, areas=None,
                   max_tiles=MAX_TILES):
    """bbox = (south, west, north, east) in degrees. Raises NetworkError when offline or when a
    tile stays corrupt after one fresh download. name_spacing_m: the same water name is kept
    at most once within this distance (lakes are cut into many tile pieces).

    areas: optional list of bboxes (one per map sheet) fetched instead of bbox, in order, sharing
    tiles; areas that would push the total past max_tiles are skipped and their indexes are
    listed in the result's `skipped` (raises ValueError only when not even the first fits)."""
    zoom = min(zoom, MAX_ZOOM)
    keys, skipped = [], []
    if areas is None:
        x0, y0, x1, y1 = tile_range(*bbox, zoom)
        keys = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
        if len(keys) > max_tiles:
            raise ValueError("area too large for OpenStreetMap tiles (%d tiles, at most %d)"
                             % (len(keys), max_tiles))
    else:
        have = set()
        for i, b in enumerate(areas):
            x0, y0, x1, y1 = tile_range(*b, zoom)
            mine = {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}
            if len(have | mine) > max_tiles:
                skipped.append(i)
                continue
            have |= mine
        if not have:
            raise ValueError("a single sheet needs more than %d OpenStreetMap tiles" % max_tiles)
        keys = sorted(have)
    template = tile_template(fetcher)
    version = template.rstrip("/").split("/")[-4] if template.count("/") >= 4 else "current"
    nt = 2 ** zoom

    def load(k):
        x, y = k
        url = template.replace("{z}", str(zoom)).replace("{x}", str(x % nt)).replace("{y}", str(y))
        rel = "openfreemap/%s/%d/%d/%d.pbf" % (version, zoom, x % nt, y)
        err = None
        for attempt in (0, 1):
            try:
                data = fetcher.fetch(url, rel, refresh=attempt == 1)
            except NotFound:
                return k, {}
            try:
                return k, mvt.decode(data)
            except mvt.MVTError as e:
                err = e
                fetcher.discard(rel)  # do not keep a corrupt tile
        raise NetworkError("vector tile %s is corrupt even after a fresh download (%s)" % (url, err))

    feats = Features()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for (x, y), layers in ex.map(load, keys):
            add_tile(feats, layers, x, y, zoom, project)
    feats.skipped = skipped
    feats.peaks = dedupe_peaks(feats.peaks)
    feats.places = _dedupe_points(feats.places)
    feats.water_names = _dedupe_points(feats.water_names, tol=name_spacing_m)
    return feats
