#!/usr/bin/env python3
"""WGS84 UTM conversion, Web Mercator tile math and distances (standard library only).

UTM uses the Krueger series to 6th order (Karney 2011, "Transverse Mercator with
an accuracy of a few nanometers"), accurate to well under a millimeter inside a
UTM zone and still to millimeters several zones away from the central meridian.

Command line:
    python3 geo.py 39.5826 -105.6688          # lat lon -> UTM
    python3 geo.py --utm 13N 442480 4381660   # UTM -> lat lon
"""
import argparse
import math
import sys

WGS84_A = 6378137.0
WGS84_F = 1 / 298.257223563
K0 = 0.9996
FALSE_EASTING = 500000.0
FALSE_NORTHING_SOUTH = 10000000.0

_n = WGS84_F / (2 - WGS84_F)
_e = math.sqrt(WGS84_F * (2 - WGS84_F))
_A = WGS84_A / (1 + _n) * (1 + _n ** 2 / 4 + _n ** 4 / 64 + _n ** 6 / 256)
_ALPHA = (
    _n / 2 - 2 * _n ** 2 / 3 + 5 * _n ** 3 / 16 + 41 * _n ** 4 / 180
    - 127 * _n ** 5 / 288 + 7891 * _n ** 6 / 37800,
    13 * _n ** 2 / 48 - 3 * _n ** 3 / 5 + 557 * _n ** 4 / 1440
    + 281 * _n ** 5 / 630 - 1983433 * _n ** 6 / 1935360,
    61 * _n ** 3 / 240 - 103 * _n ** 4 / 140 + 15061 * _n ** 5 / 26880
    + 167603 * _n ** 6 / 181440,
    49561 * _n ** 4 / 161280 - 179 * _n ** 5 / 168 + 6601661 * _n ** 6 / 7257600,
    34729 * _n ** 5 / 80640 - 3418889 * _n ** 6 / 1995840,
    212378941 * _n ** 6 / 319334400,
)
_BETA = (
    _n / 2 - 2 * _n ** 2 / 3 + 37 * _n ** 3 / 96 - _n ** 4 / 360
    - 81 * _n ** 5 / 512 + 96199 * _n ** 6 / 604800,
    _n ** 2 / 48 + _n ** 3 / 15 - 437 * _n ** 4 / 1440 + 46 * _n ** 5 / 105
    - 1118711 * _n ** 6 / 3870720,
    17 * _n ** 3 / 480 - 37 * _n ** 4 / 840 - 209261 * _n ** 5 / 4838400
    + 5569 * _n ** 6 / 90720,
    4397 * _n ** 4 / 161280 - 11 * _n ** 5 / 504 - 830251 * _n ** 6 / 7257600,
    4583 * _n ** 5 / 161280 - 108847 * _n ** 6 / 3991680,
    20648693 * _n ** 6 / 638668800,
)


def utm_zone(lat, lon):
    """Standard UTM zone number, including the Norway and Svalbard exceptions."""
    lon = ((lon + 180) % 360) - 180
    zone = int((lon + 180) // 6) + 1
    if zone > 60:
        zone = 60
    if 56 <= lat < 64 and 3 <= lon < 12:
        zone = 32
    if 72 <= lat < 84:
        if 0 <= lon < 9:
            zone = 31
        elif 9 <= lon < 21:
            zone = 33
        elif 21 <= lon < 33:
            zone = 35
        elif 33 <= lon < 42:
            zone = 37
    return zone


def central_meridian(zone):
    return -183.0 + 6.0 * zone


def latitude_band(lat):
    """MGRS latitude band letter (C..X), or '' outside 80S..84N."""
    if lat < -80 or lat > 84:
        return ""
    bands = "CDEFGHJKLMNPQRSTUVWXX"
    return bands[int((lat + 80) // 8)]


def to_utm(lat, lon, zone=None, south=None):
    """Return (easting, northing, zone, south, convergence_deg).

    zone/south may be forced so points near a zone edge stay on one grid.
    convergence is the bearing of grid north measured clockwise from true north.
    """
    if zone is None:
        zone = utm_zone(lat, lon)
    if south is None:
        south = lat < 0
    lam = math.radians(((lon - central_meridian(zone) + 180) % 360) - 180)
    phi = math.radians(lat)
    sphi = math.sin(phi)
    t = math.sinh(math.atanh(sphi) - _e * math.atanh(_e * sphi))
    clam = math.cos(lam)
    xi_p = math.atan2(t, clam)
    eta_p = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xi, eta = xi_p, eta_p
    p, q = 1.0, 0.0
    for j, a in enumerate(_ALPHA, start=1):
        s2, c2 = math.sin(2 * j * xi_p), math.cos(2 * j * xi_p)
        sh2, ch2 = math.sinh(2 * j * eta_p), math.cosh(2 * j * eta_p)
        xi += a * s2 * ch2
        eta += a * c2 * sh2
        p += 2 * j * a * c2 * ch2
        q += 2 * j * a * s2 * sh2
    easting = FALSE_EASTING + K0 * _A * eta
    northing = K0 * _A * xi + (FALSE_NORTHING_SOUTH if south else 0.0)
    gamma = math.atan2(t * math.tan(lam), math.sqrt(1 + t * t)) if abs(clam) > 1e-12 else 0.0
    gamma += math.atan2(q, p)
    return easting, northing, zone, south, math.degrees(gamma)


def from_utm(easting, northing, zone, south=False):
    """Inverse of to_utm: return (lat, lon) in degrees."""
    xi = (northing - (FALSE_NORTHING_SOUTH if south else 0.0)) / (K0 * _A)
    eta = (easting - FALSE_EASTING) / (K0 * _A)
    xi_p, eta_p = xi, eta
    for j, b in enumerate(_BETA, start=1):
        xi_p -= b * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
        eta_p -= b * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
    sh = math.sinh(eta_p)
    cxi = math.cos(xi_p)
    tau_p = math.sin(xi_p) / math.sqrt(sh * sh + cxi * cxi)
    lam = math.atan2(sh, cxi)
    tau = tau_p
    e2 = _e * _e
    for _ in range(6):
        sig = math.sinh(_e * math.atanh(_e * tau / math.sqrt(1 + tau * tau)))
        tau_i = tau * math.sqrt(1 + sig * sig) - sig * math.sqrt(1 + tau * tau)
        d = ((tau_p - tau_i) / math.sqrt(1 + tau_i * tau_i)
             * (1 + (1 - e2) * tau * tau) / ((1 - e2) * math.sqrt(1 + tau * tau)))
        tau += d
        if abs(d) < 1e-14:
            break
    lat = math.degrees(math.atan(tau))
    lon = central_meridian(zone) + math.degrees(lam)
    lon = ((lon + 180) % 360) - 180
    return lat, lon


# ---- Web Mercator (slippy map tiles) ---------------------------------------

MAX_MERCATOR_LAT = 85.05112878


def mercator_px(lat, lon, zoom, tile_size=256):
    """Global pixel coordinates at a zoom level (pixel centers at .5)."""
    lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, lat))
    n = (2 ** zoom) * tile_size
    x = (lon + 180.0) / 360.0 * n
    lr = math.radians(lat)
    y = (1 - math.log(math.tan(lr) + 1 / math.cos(lr)) / math.pi) / 2 * n
    return x, y


def tile_to_lonlat(tx, ty, zoom):
    """Lon/lat of the north-west corner of a tile (fractional tile coords ok)."""
    n = 2 ** zoom
    lon = tx / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * ty / n))))
    return lon, lat


def ground_resolution(lat, zoom, tile_size=256):
    """Meters per pixel of a Web Mercator tile at a latitude."""
    return math.cos(math.radians(lat)) * 2 * math.pi * WGS84_A / (tile_size * 2 ** zoom)


# ---- distances -----------------------------------------------------------------

def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def format_dms(value, pos, neg):
    hemi = pos if value >= 0 else neg
    v = abs(value)
    d = int(v)
    m = int((v - d) * 60)
    s = (v - d - m / 60) * 3600
    if s >= 59.95:
        s = 0
        m += 1
    if m == 60:
        m = 0
        d += 1
    return "%d\xb0%02d'%04.1f\"%s" % (d, m, s, hemi)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Convert WGS84 latitude/longitude to UTM and back (Krueger series, mm accuracy).")
    ap.add_argument("coords", nargs="*", help="lat lon (decimal degrees), or with --utm: easting northing")
    ap.add_argument("--utm", metavar="ZONE", help="convert UTM to lat/lon; ZONE like 13N or 33S")
    a = ap.parse_args(argv)
    if a.utm:
        if len(a.coords) != 2:
            ap.error("give easting northing after --utm ZONE")
        z = a.utm.strip().upper()
        if not z[:-1].isdigit() or z[-1] not in "NS":
            ap.error("ZONE must look like 13N or 33S (N/S = hemisphere)")
        lat, lon = from_utm(float(a.coords[0]), float(a.coords[1]), int(z[:-1]), z[-1] == "S")
        print("%.6f, %.6f" % (lat, lon))
        return 0
    if len(a.coords) != 2:
        ap.error("give lat lon")
    lat, lon = float(a.coords[0]), float(a.coords[1])
    if not -80 <= lat <= 84:
        print("UTM is defined from 80S to 84N; use UPS near the poles.", file=sys.stderr)
        return 1
    e, n, zone, south, gamma = to_utm(lat, lon)
    print("UTM zone %d%s (band %s): %.1f mE %.1f mN; grid convergence %.3f deg"
          % (zone, "S" if south else "N", latitude_band(lat), e, n, gamma))
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):  # Windows pipes default to cp1252, which can't print emoji
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
