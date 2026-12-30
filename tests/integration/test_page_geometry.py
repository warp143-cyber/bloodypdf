"""Turn and crop single pages with prepare --page-rotate and --page-crop.

Every page view is compared with the same change made by PyMuPDF and PDFium to the source.
Run with BLOODYPDF_OUT set to the folder that contains cli/bloodypdf:
    python3 -B -m unittest discover -s tests/integration -p test_page_geometry.py
"""

import io
import json
import sys
import unittest
from contextlib import closing
from pathlib import Path

import pymupdf
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_submission import SubmissionCase  # noqa: E402

HIDDEN = "cropped pages keep their hidden content"
CELL = 8
TURNS = (None, 90, 180, 270)
CROP = (31, 17, 101, 67)
WORDS = {
    "NorthWest": (20, 270), "NorthEast": (140, 270),
    "SouthWest": (20, 20), "SouthEast": (140, 20),
}

# Name: (page entries, parent entries, displayed whole-point size)
SHAPES = {
    "plain": ("/MediaBox [0 0 200 300]", "", (200, 300)),
    "offset": ("/MediaBox [100 50 300 350]", "", (200, 300)),
    "negative": ("/MediaBox [-120 -40 80 260]", "", (200, 300)),
    "inherited": (
        "", "/MediaBox [0 0 200 300] /CropBox [10 20 190 290] /Rotate 90", (270, 180),
    ),
    "cropped": ("/MediaBox [0 0 400 400] /CropBox [60 40 260 340]", "", (200, 300)),
    "overflow": ("/MediaBox [0 0 200 300] /CropBox [-50 30 900 250]", "", (200, 220)),
    "swapped": ("/MediaBox [260 340 60 40] /CropBox [250 60 80 320]", "", (170, 260)),
    "empty crop": ("/MediaBox [0 0 200 300] /CropBox [0 0 0 0]", "", (200, 300)),
    "scaled": ("/MediaBox [0 0 100 150] /UserUnit 2", "", (200, 300)),
    "half unit": ("/MediaBox [20 40 420 640] /UserUnit .5 /Rotate 270", "", (300, 200)),
    "fraction": ("/MediaBox [10.25 20.5 210.75 320.25]", "", (200, 299)),
    "indirect": (
        "/MediaBox 90 0 R /CropBox [91 0 R 20 190 280] /Rotate 92 0 R", "", (260, 180),
    ),
    "negative turn": ("/MediaBox [0 0 200 300] /Rotate -90", "", (300, 200)),
    "large turn": ("/MediaBox [0 0 200 300] /Rotate 450", "", (300, 200)),
}
EXTRA = {90: "[0 0 200 300]", 91: "10", 92: "90"}
PDFIUM_SHAPES = ("plain", "offset", "inherited", "cropped", "swapped", "negative turn")


def build_pdf(objects):
    """Write numbered object bodies with a cross-reference table. Object 1 is the catalog."""
    out = bytearray(b"%PDF-1.7\n")
    places = {}
    for number in sorted(objects):
        places[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, objects[number].encode("latin-1"))
    size = max(objects) + 1
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size
    for number in range(1, size):
        used = number in places
        out += b"%010d 0000%d %s \n" % (places.get(number, 0), not used, b"n" if used else b"f")
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, start)
    return bytes(out)


def one_page_pdf(entries):
    return build_pdf({
        1: "<< /Type /Catalog /Pages 2 0 R >>",
        2: "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: f"<< /Type /Page /Parent 2 0 R /Resources << >> {entries} >>",
    })


def stream(content):
    return f"<< /Length {len(content)} >>\nstream\n{content}\nendstream"


def grid():
    """Cover every box above with cells whose colors never repeat nearby."""
    lines = []
    for column in range(-16, 82):
        for row in range(-6, 82):
            red = (column * 37 % 11) / 10
            green = (row * 53 % 13) / 12
            blue = ((column + 3 * row) % 7) / 6
            lines.append(
                f"{red:.2f} {green:.2f} {blue:.2f} rg"
                f" {column * CELL} {row * CELL} {CELL} {CELL} re f"
            )
    return "\n".join(lines)


def shapes_pdf():
    """One page per shape. Each page has its own parent, so inherited values differ."""
    objects = {1: "<< /Type /Catalog /Pages 2 0 R >>", 3: stream(grid()), **EXTRA}
    parents = []
    for index, (page, parent, _) in enumerate(SHAPES.values()):
        node = 10 + 2 * index
        parents.append(f"{node} 0 R")
        objects[node] = (
            f"<< /Type /Pages /Parent 2 0 R /Kids [{node + 1} 0 R] /Count 1 {parent} >>"
        )
        objects[node + 1] = (
            f"<< /Type /Page /Parent {node} 0 R /Contents 3 0 R /Resources << >> {page} >>"
        )
    objects[2] = f"<< /Type /Pages /Kids [{' '.join(parents)}] /Count {len(parents)} >>"
    return build_pdf(objects)


def words_pdf():
    """One page with a word in each corner, a link, a note and a text field."""
    text = "\n".join(f"BT /F1 9 Tf {x} {y} Td ({word}) Tj ET" for word, (x, y) in WORDS.items())
    return build_pdf({
        1: "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [8 0 R] /DA (/F1 9 Tf 0 g)"
           " /DR << /Font << /F1 5 0 R >> >> >> >>",
        2: "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Contents 4 0 R"
           " /Resources << /Font << /F1 5 0 R >> >> /Annots [6 0 R 7 0 R 8 0 R] >>",
        4: stream(text),
        5: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        6: "<< /Type /Annot /Subtype /Link /Rect [20 270 70 282] /Border [0 0 0]"
           " /A << /S /URI /URI (https://example.invalid/) >> >>",
        7: "<< /Type /Annot /Subtype /Square /Rect [130 40 170 80] /C [1 0 0]"
           " /Contents (Check this) >>",
        8: "<< /Type /Annot /Subtype /Widget /FT /Tx /T (Name) /V (Ada) /Rect [30 100 120 120]"
           " /P 3 0 R /DA (/F1 9 Tf 0 g) /F 4 >>",
    })


def render(page):
    pixels = page.get_pixmap(alpha=False, annots=False)
    return Image.open(io.BytesIO(pixels.tobytes("png"))).convert("RGB")


def crop_text(crop):
    return ",".join(str(value) for value in crop)


def cut(image, crop):
    left, top, width, height = crop
    return image.crop((left, top, left + width, top + height))


def flags(turn=None, crop=None):
    turned = () if turn is None else ("--page-rotate", str(turn))
    return turned + (() if crop is None else ("--page-crop", crop_text(crop)))


def turned_size(size, turn):
    return size[::-1] if turn in (90, 270) else size


def page_number(name):
    return str(list(SHAPES).index(name) + 1)


class GeometryCase(SubmissionCase):
    def setUp(self):
        super().setUp()
        self.shapes = self.protect("shapes.pdf", shapes_pdf())
        self.words = self.protect("words.pdf", words_pdf())

    def refuse(self, *arguments, reason):
        with self.subTest(refused=arguments):
            before = self.files()
            value = self.prepare(*arguments, output="refused.pdf", outcome="invalid_input")
            self.assertEqual(reason, value["reason"])
            self.assertEqual(before, self.files())

    def view(self, *arguments):
        """Prepare into a file that every call replaces."""
        (self.work / "view.pdf").unlink(missing_ok=True)
        return self.prepare(*arguments, output="view.pdf")

    def viewed(self):
        with pymupdf.open(self.work / "view.pdf") as document:
            return render(document[0])

    def assert_same_image(self, expected, actual, limit=1.0):
        self.assertEqual(expected.size, actual.size)
        error = max(ImageStat.Stat(ImageChops.difference(expected, actual)).mean)
        self.assertLess(error, limit)

    def displayed(self, name, turn=None):
        """Render a source page after PyMuPDF adds the turn to its own rotation."""
        with pymupdf.open(self.shapes) as source:
            page = source[list(SHAPES).index(name)]
            page.set_rotation((page.rotation + (turn or 0)) % 360)
            return render(page)


class PageViewTests(GeometryCase):
    def test_turns_and_crops_match_pymupdf_for_every_box(self):
        for name, (_, _, size) in SHAPES.items():
            for turn in TURNS:
                for crop in (None, CROP):
                    if turn is None and crop is None:
                        continue
                    with self.subTest(shape=name, turn=turn, crop=crop):
                        self.check_view(name, size, turn, crop)

    def check_view(self, name, size, turn, crop):
        value = self.view("--pages", page_number(name), *flags(turn, crop), "shapes.pdf")
        self.assertEqual([HIDDEN] if crop else [], value["warnings"])
        # MuPDF shows an empty CropBox as a blank Letter page. PDFium shows the MediaBox, as here.
        empty = name == "empty crop"
        expected = self.displayed("plain" if empty and crop else name, turn)
        across, down = turned_size((612, 792) if empty and not crop else size, turn)
        # The fractional page takes one extra pixel in each direction.
        self.assertLessEqual(abs(expected.width - across) + abs(expected.height - down), 2)
        self.assert_same_image(cut(expected, crop) if crop else expected, self.viewed())

    def test_the_whole_visible_page_is_the_largest_crop(self):
        for name, (_, _, size) in SHAPES.items():
            for turn in TURNS:
                across, down = turned_size(size, turn)
                page = ("--pages", page_number(name))
                with self.subTest(shape=name, turn=turn):
                    self.view(*page, *flags(turn, (0, 0, across, down)), "shapes.pdf")
                    self.assertEqual((across, down), self.viewed().size)
                for crop in (
                    (0, 0, across + 1, down), (0, 0, across, down + 1),
                    (across, 0, 1, 1), (0, down, 1, 1), (4294967295,) * 4,
                ):
                    self.refuse(*page, *flags(turn, crop), "shapes.pdf", reason="invalid_crop")

    def test_compressed_page_objects_give_the_same_view(self):
        with pymupdf.open(self.shapes) as source:
            packed = source.tobytes(garbage=0, use_objstms=1)
        self.assertIn(b"/ObjStm", packed)
        self.protect("packed.pdf", packed)
        for name in ("inherited", "fraction"):
            with self.subTest(shape=name):
                self.view("--pages", page_number(name), *flags(90, CROP), "packed.pdf")
                self.assert_same_image(cut(self.displayed(name, 90), CROP), self.viewed())

    def test_settings_stay_with_their_own_input(self):
        small = (5, 6, 70, 80)
        value = self.prepare(
            "--pages", "1", "--page-rotate", "90", "shapes.pdf",
            "--page-crop", crop_text(CROP), "--pages", "1", "shapes.pdf",
            "--page-crop", crop_text(small), "--page-rotate", "180", "--pages", "1,2,1",
            "shapes.pdf", "--pages", "1", "shapes.pdf",
        )
        self.assertEqual(6, value["page_count"])
        self.assertEqual([HIDDEN], value["warnings"])
        plain = self.displayed("plain")
        upside_down = cut(self.displayed("plain", 180), small)
        expected = [
            self.displayed("plain", 90), cut(plain, CROP), upside_down,
            cut(self.displayed("offset", 180), small), upside_down, plain,
        ]
        with pymupdf.open(self.work / "output.pdf") as document:
            for index, image in enumerate(expected):
                with self.subTest(page=index + 1):
                    self.assert_same_image(image, render(document[index]))

    def test_unusable_boxes_are_refused_when_a_crop_needs_them(self):
        page = "/MediaBox [0 0 200 300]"
        for name, entries in {
            "missing": "",
            "short": "/MediaBox [0 0 200]",
            "text": "/MediaBox [0 0 (200) 300]",
            "flat": "/MediaBox [0 0 0 300]",
            "apart": f"{page} /CropBox [500 500 600 600]",
            "huge": f"/MediaBox [0 0 {'9' * 18} 300]",
            "long": f"/MediaBox [0 0 {'9' * 400}.5 300]",
            "zero unit": f"{page} /UserUnit 0",
            "large unit": f"{page} /UserUnit 1000000",
            "text unit": f"{page} /UserUnit (2)",
        }.items():
            with self.subTest(box=name):
                self.protect("odd.pdf", one_page_pdf(entries))
                self.refuse("--page-crop", "0,0,10,10", "odd.pdf", reason="unsupported_pdf")

    def test_odd_rotations_become_quarter_turns(self):
        # PDFium drops the part of a rotation that is not a whole quarter turn.
        for rotation, expected in (
            (45, 90), (135, 180), (-450, 0), (360, 90),
            (-9223372036854775808, 90), (9223372036854775807, 90),
        ):
            with self.subTest(rotation=rotation):
                entries = f"/MediaBox [0 0 200 300] /Rotate {rotation}"
                self.protect("odd.pdf", one_page_pdf(entries))
                self.view("--page-rotate", "90", "odd.pdf")
                with pymupdf.open(self.work / "view.pdf") as document:
                    kind = document.xref_get_key(document[0].xref, "Rotate")
                    self.assertIn(kind, (("int", str(expected)),))


class PageContentTests(GeometryCase):
    def test_text_links_fields_and_notes_keep_their_places(self):
        self.prepare("words.pdf", output="plain.pdf")
        for turn in TURNS[1:]:
            with self.subTest(turn=turn):
                value = self.view(*flags(turn, (10, 10, 150, 150)), "words.pdf")
                self.assertIn(HIDDEN, value["warnings"])
                with (
                    pymupdf.open(self.work / "plain.pdf") as plain,
                    pymupdf.open(self.work / "view.pdf") as turned,
                ):
                    page = turned[0]
                    self.assertEqual(turn, page.rotation)
                    self.assertEqual(self.places(plain), self.places(turned))
                    # The page stream must be copied, never rewritten.
                    self.assertEqual(plain[0].read_contents(), page.read_contents())
                    self.assertEqual("Ada", next(page.widgets()).field_value)
                    self.assertEqual("https://example.invalid/", page.get_links()[0]["uri"])

    @staticmethod
    def places(document):
        """Return the stored rectangle of each annotation, which no page view may change."""
        kind, value = document.xref_get_key(document[0].xref, "Annots")
        if kind == "xref":
            value = document.xref_object(int(value.split()[0]))
        numbers = [int(item) for item in value.strip("[] \n").replace("0 R", "").split()]
        return [
            tuple(document.xref_get_key(number, key)[1] for key in ("Subtype", "Rect"))
            for number in numbers
        ]

    def test_a_crop_shows_only_the_words_inside_it(self):
        self.view("--page-rotate", "90", "--page-crop", "0,0,150,90", "words.pdf")
        with pymupdf.open(self.work / "view.pdf") as document:
            page = document[0]
            self.assertEqual((150, 90), (page.rect.width, page.rect.height))
            area = page.rect * page.derotation_matrix
            shown = {word[4] for word in page.get_text("words", clip=area)}
        # A clockwise turn brings the bottom left corner of the page to the top left.
        self.assertEqual({"SouthWest"}, shown & set(WORDS))

    def test_pdfium_shows_the_same_pages_and_words(self):
        for name in PDFIUM_SHAPES:
            source = self.pdfium_image(self.shapes, list(SHAPES).index(name))
            for turn in TURNS:
                with self.subTest(shape=name, turn=turn):
                    self.view("--pages", page_number(name), *flags(turn, CROP), "shapes.pdf")
                    # Pillow turns the other way round.
                    expected = cut(source.rotate(-(turn or 0), expand=True), CROP)
                    actual = self.pdfium_image(self.work / "view.pdf", 0)
                    self.assert_same_image(expected, actual)
        self.view("--page-rotate", "90", "--page-crop", "0,0,150,90", "words.pdf")
        with pdfium.PdfDocument(self.work / "view.pdf") as document:
            page = document[0]
            self.assertEqual((150, 90), page.get_size())
            text = page.get_textpage()
            self.assertEqual(set(WORDS), set(text.get_text_range().split()) & set(WORDS))
            visible = text.get_text_bounded()
            self.assertEqual({"SouthWest"}, set(visible.split()) & set(WORDS))

    @staticmethod
    def pdfium_image(path, index):
        with pdfium.PdfDocument(path) as document:
            with closing(document[index].render()) as bitmap:
                return bitmap.to_pil().convert("RGB")


class PhotoPageTests(GeometryCase):
    def setUp(self):
        super().setUp()
        photo = Image.new("RGB", (120, 80))
        photo.putdata([(x * 2, y * 3, 40) for y in range(80) for x in range(120)])
        data = io.BytesIO()
        photo.save(data, "JPEG", quality=95, subsampling=0)
        self.jpeg = data.getvalue()
        self.protect("small.jpg", self.jpeg)
        self.photo = photo

    def test_a_turned_and_cropped_photo_keeps_its_jpeg(self):
        self.prepare(
            "--page-rotate", "90", "--page-crop", "10,20,50,60", "small.jpg", "small.jpg",
        )
        self.assertIn(self.jpeg, (self.work / "output.pdf").read_bytes())
        with pymupdf.open(self.work / "output.pdf") as document:
            expected = cut(self.photo.rotate(-90, expand=True), (10, 20, 50, 60))
            self.assert_same_image(expected, render(document[0]), limit=6)
            self.assert_same_image(self.photo, render(document[1]), limit=6)

    def test_a_cropped_photo_says_that_it_keeps_hidden_content(self):
        value = self.prepare("--page-crop", "10,20,50,60", "small.jpg")
        self.assertEqual([HIDDEN], value["warnings"])

    def test_a_photo_crop_outside_its_page_is_refused(self):
        self.refuse("--page-crop", "0,0,121,80", "small.jpg", reason="invalid_crop")
        self.refuse(
            "--page-rotate", "90", "--page-crop", "0,0,120,80", "small.jpg",
            reason="invalid_crop",
        )

    def test_a_photo_with_its_own_settings_takes_a_sheet_alone(self):
        photo = "small.jpg"
        turned = ("--page-rotate", "90", photo)
        for index, (inputs, rotations) in enumerate((
            ((photo, photo), [0]),
            ((*turned, photo), [90, 0]),
            ((photo, *turned), [0, 90]),
            ((*turned, *turned), [90, 90]),
            ((photo, photo, *turned, photo, photo), [0, 90, 0]),
        )):
            with self.subTest(inputs=inputs):
                output = f"sheet-{index}.pdf"
                self.prepare(*inputs, "--per-sheet", "2", output=output)
                with pymupdf.open(self.work / output) as document:
                    self.assertEqual(rotations, [page.rotation for page in document])


class PageFlagTests(GeometryCase):
    def test_flags_come_in_any_order_before_their_input(self):
        pairs = (("--pages", "1"), ("--page-rotate", "90"), ("--page-crop", crop_text(CROP)))
        saved = set()
        for order in ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)):
            self.view(*(part for position in order for part in pairs[position]), "shapes.pdf")
            saved.add((self.work / "view.pdf").read_bytes())
        self.assertEqual(1, len(saved))

    def test_malformed_values_are_usage_errors(self):
        for flag, values in {
            "--page-rotate": ("", "0", "45", "360", "-90", "90.0", "right"),
            "--page-crop": (
                "", "1,2,3", "1,2,3,4,5", "0,0,0,10", "0,0,10,0", "-1,0,10,10",
                "0,0,10.5,10", "0,0,4294967296,1", "a,0,1,1",
            ),
        }.items():
            for value in values:
                self.refuse(flag, value, "words.pdf", reason="invalid_arguments")

    def test_repeated_and_unused_flags_are_usage_errors(self):
        rotate, crop, pages = ("--page-rotate", "90"), ("--page-crop", "0,0,9,9"), ("--pages", "1")
        for flag in (rotate, crop, pages):
            self.refuse(*flag, *flag, "words.pdf", reason="invalid_arguments")
            self.refuse("words.pdf", *flag, reason="invalid_arguments")
            self.refuse(*flag, "--grayscale", "words.pdf", reason="invalid_arguments")
        self.refuse(*rotate, *pages, *rotate, "words.pdf", reason="invalid_arguments")

    def test_targets_and_streams_keep_working(self):
        page = ("--page-rotate", "90", "words.pdf")
        value = self.prepare(*page, "--target", "1MB", "--streams", "compress")
        self.assertEqual(1_000_000, value["limit_bytes"])
        with pymupdf.open(self.work / "output.pdf") as document:
            self.assertEqual(90, document[0].rotation)
        self.prepare(*page, "--target", "1KB", output="missed.pdf", outcome="limit_missed")

    def test_photo_flags_say_that_pdf_pages_are_unchanged(self):
        self.prepare("shapes.pdf", output="plain.pdf")
        for setting in (("--rotate", "90"), ("--crop", "0,0,10,10")):
            with self.subTest(setting=setting):
                value = self.view("shapes.pdf", *setting)
                self.assertEqual(
                    (self.work / "plain.pdf").read_bytes(), (self.work / "view.pdf").read_bytes(),
                )
                self.assertEqual(1, len(value["warnings"]))
                for text in ("imported PDF pages", "--page-rotate", "--page-crop"):
                    self.assertIn(text, value["warnings"][0])
        self.assertEqual([], self.view("B.png", "--rotate", "90")["warnings"])

    def test_batch_reports_the_same_notice(self):
        process = self.start(
            "batch", "shapes.pdf", "B.png", "--rotate", "90", "--output-dir", "rows",
        )
        code, stdout, stderr = self.finish(process)
        self.assertEqual((0, ""), (code, stderr))
        rows = [json.loads(line)["result"] for line in stdout.decode().splitlines()]
        self.assertEqual([1, 0], [len(row["warnings"]) for row in rows])
        self.assertIn("--page-rotate", rows[0]["warnings"][0])


class PageListTests(GeometryCase):
    def test_accepted_lists_name_existing_pages(self):
        with pymupdf.open() as document:
            for number in range(1, 6):
                document.new_page(width=100 * number, height=100)
            self.protect("five.pdf", document.tobytes())
        for pages, expected in {
            "3": [3], "2,1,2": [2, 1, 2], "2-4": [2, 3, 4], "1-1": [1], "02": [2],
            "4-": [4, 5], "4-z": [4, 5], "4-Z": [4, 5], "4-end": [4, 5],
            "z": [5], "Z": [5], "end": [5], "z-": [5], "z-z": [5], "z-5": [5],
        }.items():
            with self.subTest(pages=pages):
                self.view("--pages", pages, "five.pdf")
                with pymupdf.open(self.work / "view.pdf") as document:
                    widths = [page.rect.width for page in document]
                self.assertEqual([100 * page for page in expected], widths)

    def test_unreadable_lists_are_not_missing_pages(self):
        for pages in (
            "last", "odd", "3-1", "2-1", "1,,2", ",1", "1,", "-3", "-", "1-2-3", "1.5",
            "1 ,2", " ", "END", "+1", "z-1", "9,x", "9-8",
        ):
            self.refuse("--pages", pages, "a.pdf", reason="invalid_page_selection")
        self.refuse("--pages", "last", "B.png", reason="invalid_page_selection")

    def test_readable_lists_can_name_missing_pages(self):
        for pages in ("0", "3", "1,3", "3-", "1-3", "3-9", "9" * 30, "z-9"):
            self.refuse("--pages", pages, "a.pdf", reason="page_missing")
        self.refuse("--pages", "1", "B.png", reason="page_missing")


if __name__ == "__main__":
    unittest.main()
