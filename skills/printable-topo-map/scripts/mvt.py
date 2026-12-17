"""Mapbox Vector Tile (MVT 2.x protobuf) decoder in pure Python.

decode(data) -> {layer_name: {"extent": int, "features": [feature, ...]}}
feature = {"id": int|None, "type": 1 point | 2 line | 3 polygon,
           "props": {key: value}, "geometry": [[(x, y), ...], ...]}
Geometry is in tile coordinates (0..extent, y down). Polygon rings are returned as
separate parts (exterior and holes); fill them together with the even-odd rule.
Gzip-compressed tiles are accepted.
"""
import gzip
import struct


class MVTError(ValueError):
    pass


def _varint(buf, pos):
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise MVTError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise MVTError("varint too long")


def _fields(buf):
    """Yield (field_number, wire_type, value) for a protobuf message."""
    pos, end = 0, len(buf)
    while pos < end:
        key, pos = _varint(buf, pos)
        field, wt = key >> 3, key & 7
        if wt == 0:
            val, pos = _varint(buf, pos)
        elif wt == 1:
            if pos + 8 > end:
                raise MVTError("truncated fixed64")
            val = buf[pos:pos + 8]
            pos += 8
        elif wt == 2:
            ln, pos = _varint(buf, pos)
            if pos + ln > end:
                raise MVTError("truncated length-delimited field")
            val = buf[pos:pos + ln]
            pos += ln
        elif wt == 5:
            if pos + 4 > end:
                raise MVTError("truncated fixed32")
            val = buf[pos:pos + 4]
            pos += 4
        else:
            raise MVTError("unsupported wire type %d" % wt)
        yield field, wt, val


def _packed(buf):
    out, pos = [], 0
    while pos < len(buf):
        v, pos = _varint(buf, pos)
        out.append(v)
    return out


def _zigzag(n):
    return (n >> 1) ^ -(n & 1)


def _signed64(v):
    return v - (1 << 64) if v >= (1 << 63) else v


_VALUE_WT = {1: 2, 2: 5, 3: 1, 4: 0, 5: 0, 6: 0, 7: 0}
_LAYER_WT = {1: 2, 2: 2, 3: 2, 4: 2, 5: 0, 15: 0}
_FEATURE_WT = {1: (0,), 2: (0, 2), 3: (0,), 4: (0, 2)}


def _want(field, wt, allowed, what):
    if wt not in allowed:
        raise MVTError("%s field %d has wire type %d" % (what, field, wt))


def _value(buf):
    for f, wt, v in _fields(buf):
        if f in _VALUE_WT:
            _want(f, wt, (_VALUE_WT[f],), "value")
        if f == 1:
            return bytes(v).decode("utf-8", errors="replace")
        if f == 2:
            return struct.unpack("<f", v)[0]
        if f == 3:
            return struct.unpack("<d", v)[0]
        if f == 4:
            return _signed64(v)
        if f == 5:
            return v
        if f == 6:
            return _zigzag(v)
        if f == 7:
            return bool(v)
    return None


def decode_geometry(cmds):
    """Turn an MVT command stream into a list of parts (lists of (x, y))."""
    parts, cur = [], None
    x = y = 0
    i, n = 0, len(cmds)
    while i < n:
        ci = cmds[i]
        i += 1
        cid, count = ci & 7, ci >> 3
        if cid == 1:  # MoveTo
            for _ in range(count):
                if i + 2 > n:
                    raise MVTError("truncated MoveTo")
                x += _zigzag(cmds[i])
                y += _zigzag(cmds[i + 1])
                i += 2
                cur = [(x, y)]
                parts.append(cur)
        elif cid == 2:  # LineTo
            if cur is None:
                raise MVTError("LineTo before MoveTo")
            for _ in range(count):
                if i + 2 > n:
                    raise MVTError("truncated LineTo")
                x += _zigzag(cmds[i])
                y += _zigzag(cmds[i + 1])
                i += 2
                cur.append((x, y))
        elif cid == 7:  # ClosePath
            if cur is not None and cur:
                cur.append(cur[0])
        else:
            raise MVTError("unknown geometry command %d" % cid)
    return parts


def decode(data):
    """Decode a tile; any malformed input raises MVTError (never another exception)."""
    try:
        return _decode(data)
    except MVTError:
        raise
    except Exception as e:  # zlib/gzip errors, struct errors, recursion, ... on hostile input
        raise MVTError("malformed vector tile: %s: %s" % (type(e).__name__, e))


def _decode(data):
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    data = memoryview(bytes(data))
    layers = {}
    for f, wt, layer_buf in _fields(data):
        if f != 3:
            continue
        _want(f, wt, (2,), "tile")
        name, extent = "", 4096
        keys, values, raw_feats = [], [], []
        for lf, lwt, lv in _fields(layer_buf):
            if lf in _LAYER_WT:
                _want(lf, lwt, (_LAYER_WT[lf],), "layer")
            if lf == 1:
                name = bytes(lv).decode("utf-8", errors="replace")
            elif lf == 2:
                raw_feats.append(lv)
            elif lf == 3:
                keys.append(bytes(lv).decode("utf-8", errors="replace"))
            elif lf == 4:
                values.append(_value(lv))
            elif lf == 5:
                extent = lv
        feats = []
        for fb in raw_feats:
            fid, ftype, tags, geom = None, 0, [], []
            for ff, fwt, fv in _fields(fb):
                if ff in _FEATURE_WT:
                    _want(ff, fwt, _FEATURE_WT[ff], "feature")
                if ff == 1:
                    fid = fv
                elif ff == 2:
                    tags = _packed(fv) if fwt == 2 else [fv]
                elif ff == 3:
                    ftype = fv
                elif ff == 4:
                    geom = _packed(fv) if fwt == 2 else [fv]
            props = {}
            for k in range(0, len(tags) - 1, 2):
                ki, vi = tags[k], tags[k + 1]
                if ki < len(keys) and vi < len(values):
                    props[keys[ki]] = values[vi]
            feats.append({"id": fid, "type": ftype, "props": props,
                          "geometry": decode_geometry(geom)})
        layers[name] = {"extent": extent, "features": feats}
    return layers


# ---- encoder (used by the tests to build fixtures; small and spec-following) ----

def _enc_varint(v):
    out = bytearray()
    v &= (1 << 64) - 1
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _enc_field(field, wt, payload):
    key = _enc_varint((field << 3) | wt)
    if wt == 2:
        return key + _enc_varint(len(payload)) + payload
    return key + payload


def _enc_zigzag(n):
    return (n << 1) ^ (n >> 63)


def encode_geometry(gtype, parts):
    cmds = []
    x = y = 0
    for part in parts:
        pts = list(part)
        closed = gtype == 3 and len(pts) > 2 and pts[0] == pts[-1]
        if closed:
            pts = pts[:-1]
        if gtype == 1:
            for px, py in pts:
                cmds += [(1 << 3) | 1, _enc_zigzag(px - x), _enc_zigzag(py - y)]
                x, y = px, py
            continue
        px, py = pts[0]
        cmds += [(1 << 3) | 1, _enc_zigzag(px - x), _enc_zigzag(py - y)]
        x, y = px, py
        cmds.append(((len(pts) - 1) << 3) | 2)
        for px, py in pts[1:]:
            cmds += [_enc_zigzag(px - x), _enc_zigzag(py - y)]
            x, y = px, py
        if gtype == 3:
            cmds.append((1 << 3) | 7)
    return cmds


def encode(layers):
    """layers: {name: [(gtype, parts, props), ...]} -> tile bytes (extent 4096)."""
    out = bytearray()
    for name, feats in layers.items():
        keys, values, body = [], [], bytearray()
        body += _enc_field(15, 0, _enc_varint(2))
        body += _enc_field(1, 2, name.encode())
        for gtype, parts, props in feats:
            tags = []
            for k, v in props.items():
                if k not in keys:
                    keys.append(k)
                if v not in values:
                    values.append(v)
                tags += [keys.index(k), values.index(v)]
            fb = bytearray()
            fb += _enc_field(2, 2, b"".join(_enc_varint(t) for t in tags))
            fb += _enc_field(3, 0, _enc_varint(gtype))
            fb += _enc_field(4, 2, b"".join(_enc_varint(c) for c in encode_geometry(gtype, parts)))
            body += _enc_field(2, 2, bytes(fb))
        for k in keys:
            body += _enc_field(3, 2, k.encode())
        for v in values:
            if isinstance(v, bool):
                vb = _enc_field(7, 0, _enc_varint(int(v)))
            elif isinstance(v, int):
                vb = _enc_field(6, 0, _enc_varint(_enc_zigzag(v))) if v < 0 else _enc_field(5, 0, _enc_varint(v))
            elif isinstance(v, float):
                vb = _enc_field(3, 1, struct.pack("<d", v))
            else:
                vb = _enc_field(1, 2, str(v).encode())
            body += _enc_field(4, 2, vb)
        body += _enc_field(5, 0, _enc_varint(4096))
        out += _enc_field(3, 2, bytes(body))
    return bytes(out)
