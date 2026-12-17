"""A small, dependency-free PDF 1.4 writer: vector paths, base-14 text, images.

Coordinates are PDF points (1/72 inch) with the origin at the bottom-left.
Text uses the standard Helvetica family with WinAnsiEncoding (no embedding),
so only Latin-1-ish characters print; others become '?'.
"""
import datetime
import math
import unicodedata
import zlib

# Advance widths (1/1000 em) for ASCII 32..126 from the Adobe AFM files.
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
         556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
         1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
         667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
         333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
         556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]
_HELV_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
              556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
              975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
              667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
              333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
              611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]
_EXTRA = {0xB0: 400, 0xB7: 278, 0x95: 350, 0x96: 556, 0x97: 1000, 0xA9: 737, 0x92: 222}

FONTS = {"F1": ("Helvetica", _HELV), "F2": ("Helvetica-Bold", _HELV_BOLD),
         "F3": ("Helvetica-Oblique", _HELV)}
REGULAR, BOLD, ITALIC = "F1", "F2", "F3"


_FOLD = {"\u0142": "l", "\u0141": "L", "\u00f8": "o", "\u00d8": "O", "\u0111": "d", "\u0110": "D",
         "\u00df": "ss", "\u00e6": "ae", "\u00c6": "AE", "\u0153": "oe", "\u0152": "OE", "\u0131": "i",
         "\u0127": "h", "\u0126": "H", "\u00fe": "th", "\u00de": "Th", "\u2018": "'", "\u2019": "'",
         "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"}


def fold_text(s):
    """Map characters the WinAnsi fonts lack to close Latin equivalents (table, then accents stripped) ("W\u0101naka" -> "Wanaka")."""
    out = []
    for ch in s:
        try:
            ch.encode("cp1252")
            out.append(ch)  # printable as is (includes o-slash, sharp s, ae)
            continue
        except UnicodeEncodeError:
            pass
        if ch in _FOLD:
            out.append(_FOLD[ch])
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        out.append(base if base else ch)
    return "".join(out)


def encode_text(s):
    return fold_text(s).encode("cp1252", errors="replace")


def text_width(s, size, font=REGULAR):
    table = FONTS[font][1]
    w = 0
    for b in encode_text(s):
        if 32 <= b <= 126:
            w += table[b - 32]
        else:
            w += _EXTRA.get(b, 556)
    return w * size / 1000.0


def _num(v):
    if isinstance(v, int):
        return str(v)
    s = "%.2f" % v
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _pdf_string(s):
    out = bytearray(b"(")
    for b in encode_text(s):
        if b in (0x28, 0x29, 0x5C):
            out += b"\\" + bytes([b])
        elif 32 <= b <= 126:
            out.append(b)
        else:
            out += b"\\%03o" % b
    out += b")"
    return out.decode("latin-1")


class Canvas:
    """Accumulates a page content stream."""

    def __init__(self, width, height):
        self.width, self.height = width, height
        self.ops = []
        self.images = {}      # name -> Image
        self.gstates = {}     # name -> dict
        self.fonts_used = set()

    # -- state
    def save(self):
        self.ops.append("q")

    def restore(self):
        self.ops.append("Q")

    def stroke_color(self, r, g, b):
        self.ops.append("%s %s %s RG" % (_num(r), _num(g), _num(b)))

    def fill_color(self, r, g, b):
        self.ops.append("%s %s %s rg" % (_num(r), _num(g), _num(b)))

    def line_width(self, w):
        self.ops.append("%s w" % _num(w))

    def line_cap(self, c):
        self.ops.append("%d J" % c)

    def line_join(self, j):
        self.ops.append("%d j" % j)

    def dash(self, pattern=(), phase=0):
        self.ops.append("[%s] %s d" % (" ".join(_num(p) for p in pattern), _num(phase)))

    def graphics_state(self, name, **params):
        """Register and apply an ExtGState, e.g. ca=0.5, BM='Multiply'."""
        self.gstates[name] = params
        self.ops.append("/%s gs" % name)

    # -- paths
    def move_to(self, x, y):
        self.ops.append("%s %s m" % (_num(x), _num(y)))

    def line_to(self, x, y):
        self.ops.append("%s %s l" % (_num(x), _num(y)))

    def close(self):
        self.ops.append("h")

    def polyline(self, pts, close=False):
        if not pts:
            return
        out = ["%s %s m" % (_num(pts[0][0]), _num(pts[0][1]))]
        for x, y in pts[1:]:
            out.append("%s %s l" % (_num(x), _num(y)))
        if close:
            out.append("h")
        self.ops.append(" ".join(out))

    def rect(self, x, y, w, h):
        self.ops.append("%s %s %s %s re" % (_num(x), _num(y), _num(w), _num(h)))

    def circle(self, cx, cy, r):
        k = 0.5523 * r
        self.ops.append(
            "%s %s m %s %s %s %s %s %s c %s %s %s %s %s %s c %s %s %s %s %s %s c %s %s %s %s %s %s c h" % tuple(
                _num(v) for v in (
                    cx + r, cy,
                    cx + r, cy + k, cx + k, cy + r, cx, cy + r,
                    cx - k, cy + r, cx - r, cy + k, cx - r, cy,
                    cx - r, cy - k, cx - k, cy - r, cx, cy - r,
                    cx + k, cy - r, cx + r, cy - k, cx + r, cy)))

    def stroke(self):
        self.ops.append("S")

    def fill(self, even_odd=False):
        self.ops.append("f*" if even_odd else "f")

    def fill_stroke(self):
        self.ops.append("B")

    def clip_rect(self, x, y, w, h):
        self.rect(x, y, w, h)
        self.ops.append("W n")

    def end_path(self):
        self.ops.append("n")

    # -- text
    def text(self, x, y, s, size, font=REGULAR, angle=0.0, align="left", halo=None,
             color=(0, 0, 0)):
        """Draw a single line of text. align: left/center/right. halo: (width, rgb) or None."""
        if not s:
            return
        self.fonts_used.add(font)
        w = text_width(s, size, font)
        dx = {"left": 0.0, "center": -w / 2, "right": -w}[align]
        a = math.radians(angle)
        ca, sa = math.cos(a), math.sin(a)
        tx, ty = x + dx * ca, y + dx * sa
        mat = "%.5f %.5f %.5f %.5f %s %s Tm" % (ca, sa, -sa, ca, _num(tx), _num(ty)) if angle else \
            "1 0 0 1 %s %s Tm" % (_num(tx), _num(ty))
        body = _pdf_string(s)
        if halo:
            hw, hc = halo
            self.ops.append("q %s %s %s RG %s w 1 j BT /%s %s Tf 1 Tr %s %s Tj ET Q" % (
                _num(hc[0]), _num(hc[1]), _num(hc[2]), _num(hw), font, _num(size), mat, body))
        self.ops.append("q %s %s %s rg BT /%s %s Tf %s %s Tj ET Q" % (
            _num(color[0]), _num(color[1]), _num(color[2]), font, _num(size), mat, body))

    # -- images
    def image(self, name, img, x, y, w, h):
        self.images[name] = img
        self.ops.append("q %s 0 0 %s %s %s cm /%s Do Q" % (_num(w), _num(h), _num(x), _num(y), name))

    def content(self):
        return ("\n".join(self.ops) + "\n").encode("latin-1")


class Image:
    """8-bit image. data: bytes, row-major from the top row; colors 1 (gray) or 3 (RGB)."""

    def __init__(self, width, height, data, colors=3, interpolate=True):
        assert len(data) == width * height * colors, "image data size mismatch"
        self.width, self.height, self.data, self.colors = width, height, data, colors
        self.interpolate = interpolate


class Document:
    def __init__(self, title="", author="", subject="", creator=""):
        self.pages = []
        self.info = {"Title": title, "Author": author, "Subject": subject, "Creator": creator,
                     "Producer": "printable-topo-map pdfgen"}

    def add_page(self, canvas):
        self.pages.append(canvas)

    def to_bytes(self, compress=True):
        objs = []  # index i -> object number i+1

        def reserve():
            objs.append(None)
            return len(objs)

        def put(num, body):
            objs[num - 1] = body

        def stream(dict_entries, data, flate):
            if flate:
                data = zlib.compress(data, 6)
                dict_entries = dict_entries + " /Filter /FlateDecode"
            return (("<< %s /Length %d >>\nstream\n" % (dict_entries, len(data))).encode("latin-1")
                    + data + b"\nendstream")

        catalog = reserve()
        pages_num = reserve()
        font_nums = {}
        for key, (base, _) in FONTS.items():
            n = reserve()
            font_nums[key] = n
            put(n, ("<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
                    % base).encode("latin-1"))
        page_nums = []
        for canvas in self.pages:
            pnum = reserve()
            cnum = reserve()
            page_nums.append(pnum)
            xobjs = []
            for name, img in canvas.images.items():
                inum = reserve()
                cs = "/DeviceRGB" if img.colors == 3 else "/DeviceGray"
                put(inum, stream("/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s "
                                 "/BitsPerComponent 8%s" % (img.width, img.height, cs,
                                                            " /Interpolate true" if img.interpolate else ""),
                                 bytes(img.data), True))
                xobjs.append("/%s %d 0 R" % (name, inum))
            gs = []
            for name, params in canvas.gstates.items():
                parts = []
                for k, v in params.items():
                    parts.append("/%s %s" % (k, ("/" + v) if isinstance(v, str) else _num(v)))
                gs.append("/%s << /Type /ExtGState %s >>" % (name, " ".join(parts)))
            res = "/Font << %s >>" % " ".join("/%s %d 0 R" % (k, n) for k, n in font_nums.items())
            if xobjs:
                res += " /XObject << %s >>" % " ".join(xobjs)
            if gs:
                res += " /ExtGState << %s >>" % " ".join(gs)
            put(cnum, stream("", canvas.content(), compress))
            put(pnum, ("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %s %s] /Resources << %s >> "
                       "/Contents %d 0 R >>" % (pages_num, _num(canvas.width), _num(canvas.height),
                                                res, cnum)).encode("latin-1"))
        put(pages_num, ("<< /Type /Pages /Kids [%s] /Count %d >>" % (
            " ".join("%d 0 R" % n for n in page_nums), len(page_nums))).encode("latin-1"))
        put(catalog, ("<< /Type /Catalog /Pages %d 0 R >>" % pages_num).encode("latin-1"))
        info = reserve()
        now = datetime.datetime.now(datetime.timezone.utc).strftime("D:%Y%m%d%H%M%SZ")
        entries = " ".join("/%s %s" % (k, _pdf_string(v)) for k, v in self.info.items() if v)
        put(info, ("<< %s /CreationDate (%s) >>" % (entries, now)).encode("latin-1"))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n" % (len(objs) + 1)
        out += b"0000000000 65535 f \n"
        for off in offsets:
            out += b"%010d 00000 n \n" % off
        out += (b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(objs) + 1, catalog, info, xref))
        return bytes(out)

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.to_bytes())
