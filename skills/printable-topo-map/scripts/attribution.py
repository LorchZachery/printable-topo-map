"""Required attribution for AWS Terrain Tiles, by region.

Text copied verbatim from the "Required attribution" block of
https://raw.githubusercontent.com/tilezen/joerd/master/docs/attribution.md (retrieved 2026-12-17),
with line wrapping removed. Each notice is printed when the map overlaps the (generous) bounding
box of the dataset's region; the USGS and ETOPO1 notices are global and always printed.
"""

SOURCE_URL = "https://github.com/tilezen/joerd/blob/master/docs/attribution.md"
PREFIX = "Elevation: Terrain Tiles on AWS (Mapzen/Tilezen)"

# (notice, [(south, west, north, east), ...] or None for global)
NOTICES = [
    ("ArcticDEM terrain data DEM(s) were created from DigitalGlobe, Inc., imagery and funded under "
     "National Science Foundation awards 1043681, 1559691, and 1542736", [(60.0, -180.0, 90.0, 180.0)]),
    ("Australia terrain data \u00a9 Commonwealth of Australia (Geoscience Australia) 2017",
     [(-44.5, 112.0, -9.0, 154.5)]),
    ("Austria terrain data \u00a9 offene Daten \u00d6sterreichs \u2013 Digitales Gel\u00e4ndemodell (DGM) "
     "\u00d6sterreich", [(46.3, 9.5, 49.1, 17.2)]),
    ("Canada terrain data contains information licensed under the Open Government Licence \u2013 Canada",
     [(41.6, -141.1, 84.0, -52.5)]),
    ("Europe terrain data produced using Copernicus data and information funded by the European Union - "
     "EU-DEM layers", [(34.0, -32.0, 72.0, 45.0)]),
    ("Mexico terrain data source: INEGI, Continental relief, 2016", [(14.4, -118.5, 32.8, -86.6)]),
    ("New Zealand terrain data Copyright 2011 Crown copyright (c) Land Information New Zealand and the "
     "New Zealand Government (All rights reserved)", [(-47.5, 166.0, -34.0, 179.0),
                                                     (-44.6, -177.0, -43.4, -176.0)]),
    ("Norway terrain data \u00a9 Kartverket", [(57.9, 4.5, 71.3, 31.2)]),
    ("United Kingdom terrain data \u00a9 Environment Agency copyright and/or database right 2015. "
     "All rights reserved", [(49.8, -8.7, 60.9, 1.8)]),
    ("Global ETOPO1 terrain data U.S. National Oceanic and Atmospheric Administration", None),
    ("United States 3DEP (formerly NED) and global GMTED2010 and SRTM terrain data courtesy of the "
     "U.S. Geological Survey", None),
]


def _overlaps(bbox, box):
    s, w, n, e = bbox
    bs, bw, bn, be = box
    if n < bs or s > bn:
        return False
    for shift in (-360.0, 0.0, 360.0):  # bbox may be unwrapped across 180 degrees
        if e + shift >= bw and w + shift <= be:
            return True
    return False


def notices(bbox):
    """Notices that apply to a (south, west, north, east) bbox in degrees, regional ones first."""
    out = []
    for text, boxes in NOTICES:
        if boxes is None or any(_overlaps(bbox, b) for b in boxes):
            out.append(text)
    return out


def text_for(bbox):
    return "%s: %s" % (PREFIX, "; ".join(notices(bbox)))  # the caller adds the final period
