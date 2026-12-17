"""The hand-written PDF must be structurally valid: header, objects, xref offsets, streams."""
import os
import tempfile
import unittest

import helpers
import pdfgen


def sample_doc():
    doc = pdfgen.Document(title="Test (map) \\ one", author="a")
    c = pdfgen.Canvas(612, 792)
    c.save()
    c.clip_rect(10, 10, 500, 500)
    c.image("Img", pdfgen.Image(4, 3, bytes(range(36)), 3), 10, 10, 100, 75)
    c.restore()
    c.stroke_color(1, 0, 0)
    c.line_width(0.5)
    c.dash((3, 1))
    c.polyline([(0, 0), (10.123456, 20), (30, 40)])
    c.stroke()
    c.circle(100, 100, 5)
    c.fill()
    c.text(50, 50, "Peak (14,060 ft) \\ 39\xb0N", 8, pdfgen.BOLD, angle=30, halo=(1.5, (1, 1, 1)))
    c.graphics_state("GS1", ca=0.5, BM="Multiply")
    doc.add_page(c)
    c2 = pdfgen.Canvas(842, 595)
    c2.image("Gray", pdfgen.Image(2, 2, b"\x00\x40\x80\xff", 1), 0, 0, 10, 10)
    c2.text(10, 10, "page two", 10)
    doc.add_page(c2)
    return doc


class Structure(unittest.TestCase):
    def test_xref_offsets_and_streams(self):
        data = sample_doc().to_bytes()
        objs = helpers.check_pdf(data)
        self.assertEqual(helpers.page_count(data), 2)
        self.assertTrue(any(b"/BaseFont /Helvetica-Bold" in b for b in objs.values()))
        self.assertTrue(any(b"/MediaBox [0 0 842 595]" in b for b in objs.values()))
        self.assertTrue(any(b"/ExtGState" in b and b"/BM /Multiply" in b for b in objs.values()))

    def test_text_is_escaped_and_encoded(self):
        data = sample_doc().to_bytes()
        content = b"".join(helpers.content_streams(data))
        self.assertIn(b"(Peak \\(14,060 ft\\) \\\\ 39\\260N) Tj", content)
        self.assertIn(b"1 Tr", content)  # halo pass
        self.assertIn(b"/Title (Test \\(map\\) \\\\ one)", data)

    def test_save_and_reparse_with_pypdf_if_available(self):
        doc = sample_doc()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.pdf")
            doc.save(p)
            with open(p, "rb") as f:
                helpers.check_pdf(f.read())
            try:
                import pypdf
            except ImportError:
                self.skipTest("pypdf not installed (optional cross-check)")
            r = pypdf.PdfReader(p, strict=True)
            self.assertEqual(len(r.pages), 2)
            self.assertIn("page two", r.pages[1].extract_text())

    def test_image_size_mismatch_is_caught(self):
        with self.assertRaises(AssertionError):
            pdfgen.Image(4, 4, b"\x00" * 10, 3)

    def test_uncompressed_output_still_valid(self):
        data = sample_doc().to_bytes(compress=False)
        helpers.check_pdf(data)
        self.assertIn(b"BT /F2 8 Tf", data)

    def test_checker_detects_bad_offset(self):
        data = bytearray(sample_doc().to_bytes())
        i = data.index(b"xref") + len(b"xref\n0 ")
        line2 = data.index(b"\n", data.index(b"65535 f", i)) + 1
        data[line2:line2 + 10] = b"0000000001"
        with self.assertRaises(AssertionError):
            helpers.check_pdf(bytes(data))


class Metrics(unittest.TestCase):
    def test_text_width(self):
        self.assertAlmostEqual(pdfgen.text_width("0", 10), 5.56)
        self.assertAlmostEqual(pdfgen.text_width("Mi", 10), 8.33 + 2.22)
        self.assertGreater(pdfgen.text_width("W", 10, pdfgen.BOLD), pdfgen.text_width("i", 10, pdfgen.BOLD))
        self.assertAlmostEqual(pdfgen.text_width("\xb0", 10), 4.0)

    def test_non_latin_text_degrades_to_question_marks(self):
        self.assertEqual(pdfgen.encode_text("Fuji \u5bcc"), b"Fuji ?")


if __name__ == "__main__":
    unittest.main()
