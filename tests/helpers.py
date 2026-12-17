"""Shared test helpers: import path, a tiny PNG encoder, synthetic tiles, a PDF checker."""
import math
import os
import re
import struct
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "printable-topo-map", "scripts")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)


def _chunk(typ, body):
    return struct.pack(">I", len(body)) + typ + body + struct.pack(">I", zlib.crc32(typ + body) & 0xFFFFFFFF)


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else (b if pb <= pc else c)


def make_png(width, height, rows, ctype=2, filters=(0,), palette=None):
    """Encode rows (bytes per row, already in the color type's layout) as an 8-bit PNG,
    cycling through the given filter types row by row."""
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    raw = bytearray()
    prev = bytes(width * bpp)
    for i, row in enumerate(rows):
        f = filters[i % len(filters)]
        if f == 0:
            raw += b"\x00" + bytes(row)
            prev = row
            continue
        out = bytearray()
        for x in range(len(row)):
            a = row[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            pred = {0: 0, 1: a, 2: b, 3: (a + b) // 2, 4: _paeth(a, b, c)}[f]
            out.append((row[x] - pred) & 255)
        raw += bytes([f]) + out
        prev = row
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, ctype, 0, 0, 0))
    if palette:
        png += _chunk(b"PLTE", palette)
    return png + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")


def terrarium_rgb(elev):
    v = elev + 32768.0
    r = int(v // 256)
    g = int(v - r * 256)
    b = int((v - math.floor(v)) * 256)
    return bytes([r, g, b])


def synthetic_elevation(gx, gy, zoom):
    """Smooth hills as a function of global pixel coords at `zoom` (~1-2 km wavelength)."""
    s = 2 ** (zoom - 14)
    return 2500.0 + 300.0 * math.sin(gx / (90.0 * s)) * math.cos(gy / (70.0 * s)) + 80.0 * math.sin(gy / (400.0 * s))


def terrarium_tile(z, x, y):
    rows = []
    for r in range(256):
        row = bytearray()
        for c in range(256):
            row += terrarium_rgb(synthetic_elevation(x * 256 + c + 0.5, y * 256 + r + 0.5, z))
        rows.append(bytes(row))
    return make_png(256, 256, rows, 2, filters=(0,))


def fake_getter(osm=True, mvt_bytes=None, fail_terrain=False):
    """A stand-in for net.http_get serving synthetic tiles; records requested URLs."""
    import net
    calls = []

    def get(url):
        calls.append(url)
        m = re.search(r"terrarium/(\d+)/(\d+)/(\d+)\.png$", url)
        if m:
            if fail_terrain:
                raise net.NetworkError("simulated outage for %s" % url)
            return terrarium_tile(*map(int, m.groups()))
        if "openfreemap" in url:
            if not osm:
                raise net.NetworkError("simulated outage for %s" % url)
            if url.rstrip("/").endswith("/planet"):
                return (b'{"tilejson":"3.0.0","tiles":["https://tiles.openfreemap.org/planet/'
                        b'20990101_000000_pt/{z}/{x}/{y}.pbf"]}')
            return mvt_bytes or b""
        raise net.NetworkError("unexpected host in test: %s" % url)
    get.calls = calls
    return get


def check_pdf(data):
    """Validate PDF structure by hand; returns {obj_number: body_bytes}. Raises AssertionError."""
    assert data.startswith(b"%PDF-1."), "missing header"
    assert data.rstrip().endswith(b"%%EOF"), "missing %%EOF"
    m = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data)
    assert m, "no startxref"
    xref = int(m.group(1))
    assert data[xref:xref + 4] == b"xref", "startxref does not point at the xref table"
    head = re.match(rb"xref\s+0\s+(\d+)\s+", data[xref:])
    assert head, "bad xref header"
    count = int(head.group(1))
    pos = xref + head.end()
    entries = [data[pos + 20 * i: pos + 20 * (i + 1)] for i in range(count)]
    assert entries[0].startswith(b"0000000000 65535 f"), "bad free entry"
    objs = {}
    for num, e in enumerate(entries[1:], start=1):
        assert len(e) == 20 and e[17:18] == b"n", "xref entry %d malformed: %r" % (num, e)
        off = int(e[:10])
        hdr = b"%d 0 obj" % num
        assert data[off:off + len(hdr)] == hdr, "xref offset for object %d is wrong" % num
        end = data.index(b"endobj", off)
        objs[num] = data[off + len(hdr):end]
    trailer = data[pos + 20 * count:]
    size = int(re.search(rb"/Size (\d+)", trailer).group(1))
    assert size == count, "trailer /Size %d != xref count %d" % (size, count)
    root = int(re.search(rb"/Root (\d+) 0 R", trailer).group(1))
    assert b"/Type /Catalog" in objs[root]
    for num, body in objs.items():
        sm = re.search(rb"/Length (\d+)\s*>>\s*stream\n", body)
        if sm:
            ln = int(sm.group(1))
            start = sm.end()
            stream = body[start:start + ln]
            assert body[start + ln:start + ln + 10].startswith(b"\nendstream"), \
                "stream length wrong in object %d" % num
            if b"/FlateDecode" in body[:sm.start()]:
                raw = zlib.decompress(stream)
                wm = re.search(rb"/Width (\d+) /Height (\d+)", body)
                if wm:
                    ch = 3 if b"/DeviceRGB" in body else 1
                    assert len(raw) == int(wm.group(1)) * int(wm.group(2)) * ch, "image size mismatch"
    return objs


def page_count(data):
    return int(re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", data).group(1))


def content_streams(data):
    """Decompressed page content streams (text operators are searchable)."""
    out = []
    for num, body in check_pdf(data).items():
        sm = re.search(rb"<<\s*/Filter /FlateDecode /Length (\d+)\s*>>\s*stream\n", body)
        if sm:
            out.append(zlib.decompress(body[sm.end():sm.end() + int(sm.group(1))]))
    return out
