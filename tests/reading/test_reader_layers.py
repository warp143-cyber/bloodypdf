"""End-to-end tests for layers that a PDF switches off.

Set BLOODYPDF_READER to the built executable. A missing or wrong value fails the
suite. Every PDF is generated here. A viewer shows none of the content that these
tests call hidden, so no reader command may return it.
"""

import base64
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

TIMEOUT_SECONDS = 60
MAX_INPUT_BYTES = 128 * 1024 * 1024
PAGE = b"/Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
SHOWN = b"BT /F1 12 Tf 72 720 Td (VISIBLE WORDS) Tj ET\n"
SECRET = b"BT /F1 12 Tf 72 600 Td (INTERNAL ONLY) Tj ET\n"
CAFE = b"BT /F1 12 Tf 72 500 Td (Caf\xe9 un Caf\xe9 deux Caf\xe9) Tj ET\n"
WARNING = (
    b"Warning, hidden layers could not be checked, so the result may include"
    b" content that is not visible\n"
)

# A stream filter and the function that encodes for it.
ASCII85 = (b"/ASCII85Decode", lambda data: base64.a85encode(data) + b"~>")

# Objects 10 to 14 are the groups of every document made by `layered`.
OFF, ON, VIEW_OFF, VIEW_ON, DESIGN = (b"%d 0 R" % n for n in range(10, 15))
GROUPS = {
    10: b"<< /Type /OCG /Name (Notes) >>",
    11: b"<< /Type /OCG /Name (Notes) >>",
    12: b"<< /Type /OCG /Name (A) /Usage << /View << /ViewState /OFF >> >> >>",
    13: b"<< /Type /OCG /Name (B) /Usage << /View << /ViewState /ON >> >> >>",
    14: b"<< /Type /OCG /Name (C) /Intent /Design >>",
}


def stream(dictionary, data):
    return b"<< %s /Length %d >>\nstream\n%s\nendstream" % (dictionary, len(data), data)


def form(word, extra=b""):
    head = b"/Type /XObject /Subtype /Form /BBox [0 0 612 792]"
    fonts = b"/Resources << /Font << /F1 3 0 R >> >>"
    return stream(b"%s %s %s" % (head, fonts, extra), b"BT /F1 12 Tf (%s) Tj ET\n" % word)


def image(color, extra=b""):
    return stream(
        b"/Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB"
        b" /BitsPerComponent 8 " + extra,
        color * 4,
    )


def membership(entries):
    return b"<< /Type /OCMD %s >>" % entries


def place(index, name):
    return b"q 1 0 0 1 72 %d cm /%s Do Q\n" % (700 - 20 * index, name)


def layered(content, config=b"/OFF [10 0 R]", resources=b"", extra=None):
    """Return a one-page document as object bodies keyed by number."""
    groups = b" ".join(b"%d 0 R" % number for number in GROUPS)
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R /OCProperties << /OCGs [%s] /D << %s >> >> >>"
        % (groups, config),
        2: b"<< /Type /Pages /Count 1 /Kids [4 0 R] >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
        b" /Encoding /WinAnsiEncoding >>",
        4: b"<< %s /Resources << /Font << /F1 3 0 R >> %s >> /Contents 5 0 R >>"
        % (PAGE, resources),
        5: stream(b"", content),
        **GROUPS,
        **(extra or {}),
    }


def with_forms(targets, config, extra=None):
    """Draw one word per entry, each in a form that belongs to its own layer."""
    extra = dict(extra or {})
    names, content = b"", b""
    for index, (word, target) in enumerate(targets.items()):
        extra[50 + index] = form(word.encode(), b"/OC " + target)
        names += b"/X%d %d 0 R " % (index, 50 + index)
        content += place(index, b"X%d" % index)
    return layered(content, config, b"/XObject << %s >>" % names, extra)


def classic(objects, trailer=b"", prefix=b"", base=0):
    """Write a classic table. `base` is the offset that the table counts from."""
    output = bytearray(prefix + b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for number, body in sorted(objects.items()):
        offsets[number] = len(output) - base
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    return bytes(output) + table(offsets, len(output) - base, max(objects) + 1, trailer)


def table(offsets, start, size, trailer=b""):
    rows = b"xref\n0 1\n0000000000 65535 f \n"
    for number, offset in sorted(offsets.items()):
        rows += b"%d 1\n%010d 00000 n \n" % (number, offset)
    rows += b"trailer\n<< /Size %d /Root 1 0 R %s >>\n" % (size, trailer)
    return rows + b"startxref\n%d\n%%%%EOF\n" % start


def updated(data, objects, size):
    """Append one incremental update to a classic file."""
    previous = int(data.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    output = bytearray(data)
    offsets = {}
    for number, body in sorted(objects.items()):
        offsets[number] = len(output)
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    return bytes(output) + table(offsets, len(output), size, b"/Prev %d" % previous)


def packed(objects, seal=lambda number, body: body, trailer=b"",
           coding=(b"/FlateDecode", zlib.compress)):
    """Keep every dictionary in one object stream, indexed by an xref stream."""
    inside = {n: b for n, b in sorted(objects.items()) if b"stream" not in b}
    header, body = b"", b""
    for number, value in inside.items():
        header += b"%d %d " % (number, len(body))
        body += value + b" "
    holder, index = max(objects) + 1, max(objects) + 2
    outside = {n: b for n, b in objects.items() if n not in inside}
    outside[holder] = stream(
        b"/Type /ObjStm /N %d /First %d /Filter %s" % (len(inside), len(header), coding[0]),
        coding[1](header + body),
    )
    output = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    rows = {0: (0, 0, 65535)}
    rows.update({n: (2, holder, i) for i, n in enumerate(inside)})
    for number, value in sorted(outside.items()):
        rows[number] = (1, len(output), 0)
        output += b"%d 0 obj\n%s\nendobj\n" % (number, seal(number, value))
    start = len(output)
    rows[index] = (1, start, 0)
    data = b"".join(
        kind.to_bytes(1, "big") + where.to_bytes(4, "big") + last.to_bytes(2, "big")
        for kind, where, last in (rows.get(n, (0, 0, 0)) for n in range(index + 1))
    )
    entries = b"/Type /XRef /Size %d /Root 1 0 R /W [1 4 2] %s" % (index + 1, trailer)
    output += b"%d 0 obj\n%s\nendobj\n" % (index, stream(entries, data))
    return bytes(output) + b"startxref\n%d\n%%%%EOF\n" % start


def rc4(key, data):
    state, j = list(range(256)), 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    output, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        output.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(output)


def security():
    """Return a function that encrypts one stream for an empty password, and the trailer entries."""
    padding = bytes.fromhex(
        "28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A"
    )
    identifier = b"0123456789abcdef"
    owner = rc4(hashlib.md5(padding).digest()[:5], padding)
    key = hashlib.md5(padding + owner + b"\xfc\xff\xff\xff" + identifier).digest()[:5]

    def seal(number, body):
        head, rest = body.split(b"stream\n", 1)
        content, tail = rest.rsplit(b"\nendstream", 1)
        own_key = hashlib.md5(key + number.to_bytes(3, "little") + b"\x00\x00").digest()[:10]
        return head + b"stream\n" + rc4(own_key, content) + b"\nendstream" + tail

    trailer = (
        b"/ID [<%s> <%s>] /Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <%s> /U <%s> >>"
        % (
            identifier.hex().encode(),
            identifier.hex().encode(),
            owner.hex().encode(),
            rc4(key, padding).hex().encode(),
        )
    )
    return seal, trailer


def encrypted(objects):
    """Encrypt the page content for an empty password. No other object needs it."""
    seal, trailer = security()
    return classic({**objects, 5: seal(5, objects[5])}, trailer)


class LayerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        value = os.environ.get("BLOODYPDF_READER")
        if not value:
            raise AssertionError("BLOODYPDF_READER must name the reader executable")
        cls.reader = Path(value).resolve()
        if not cls.reader.is_file():
            raise AssertionError(f"BLOODYPDF_READER is not a file, got {cls.reader}")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name).resolve() / "layers.pdf"

    def run_reader(self, *args):
        return subprocess.run(
            [str(self.reader), args[0], str(self.path), *map(str, args[1:])],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )

    def read(self, data, *args, stderr=b""):
        """Run one command on `data`, which must stay untouched."""
        self.path.write_bytes(data)
        result = self.run_reader(*args)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(stderr, result.stderr)
        self.assertEqual(data, self.path.read_bytes(), "reader changed the file")
        return result.stdout.decode("utf-8")

    def words(self, data, **options):
        return self.read(data, "text", **options).split()

    def hits(self, data, query):
        """Follow the cursor and count every match."""
        count, cursor = 0, "1:0"
        for _ in range(20):
            hit = json.loads(self.read(data, "search", "--query", query, "--cursor", cursor))
            count += "page" in hit
            cursor = hit["next"]
            if cursor is None:
                return count
        raise AssertionError("search does not end")


class HiddenObjectTest(LayerCase):
    """Images and forms whose own /OC entry names a layer."""

    def shown(self, targets, config, extra=None):
        return set(self.words(classic(with_forms(targets, config, extra))))

    def test_default_states_decide_what_is_returned(self):
        targets = {"First": OFF, "Second": ON}
        both = {"First", "Second"}
        for config, wanted in [
            (b"", both),
            (b"/OFF [10 0 R]", {"Second"}),
            (b"/OFF [10 0 R 99 0 R null]", {"Second"}),
            (b"/ON [10 0 R] /OFF [10 0 R]", {"Second"}),
            (b"/BaseState /OFF", set()),
            (b"/BaseState /OFF /ON [11 0 R]", {"Second"}),
            (b"/BaseState /ON /OFF [10 0 R 11 0 R]", set()),
        ]:
            with self.subTest(config=config):
                self.assertEqual(wanted, self.shown(targets, config))

    def test_view_event_overrides_the_default_state(self):
        targets = {"First": VIEW_OFF, "Second": VIEW_ON}
        event = b"/OFF [13 0 R] /AS [<< /Event /%s /Category [/View] /OCGs [12 0 R 13 0 R] >>]"
        self.assertEqual({"Second"}, self.shown(targets, event % b"View"))
        self.assertEqual({"First"}, self.shown(targets, event % b"Print"))
        self.assertEqual({"First", "Second"}, self.shown(targets, b""))

    def test_view_event_without_group_list(self):
        targets = {"Hidden": VIEW_OFF, "Shown": VIEW_ON, "Control": ON}
        event = b"/OFF [13 0 R] /AS [<< /Event /View /Category [/View] %s >>]"
        for groups, wanted in (
            (b"/OCGs [12 0 R 13 0 R]", {"Shown", "Control"}),
            (b"/OCGs [12 0 R]", {"Control"}),
            (b"/OCGs []", {"Hidden", "Control"}),
            (b"", {"Shown", "Control"}),
        ):
            for encode in (classic, packed):
                with self.subTest(groups=groups, form=encode.__name__):
                    data = encode(with_forms(targets, event % groups))
                    self.assertEqual(wanted, set(self.words(data)))
                    self.assertEqual(int("Hidden" in wanted), self.hits(data, "Hidden"))
                    self.assertEqual(1, self.hits(data, "Control"))

    def test_layers_for_other_purposes_stay_visible(self):
        self.assertEqual({"Plan"}, self.shown({"Plan": DESIGN}, b"/OFF [14 0 R]"))
        self.assertEqual(set(), self.shown({"Plan": DESIGN}, b"/OFF [14 0 R] /Intent /All"))

    def test_membership_policies(self):
        """Group 10 is off and group 11 is on."""
        policies = {
            "OneOff": (b"/OCGs 10 0 R", False),
            "OneOn": (b"/OCGs 11 0 R", True),
            "AnyOnMixed": (b"/OCGs [10 0 R 11 0 R] /P /AnyOn", True),
            "AnyOnOff": (b"/OCGs [10 0 R] /P /AnyOn", False),
            "AllOnMixed": (b"/OCGs [10 0 R 11 0 R] /P /AllOn", False),
            "AllOnOn": (b"/OCGs [11 0 R] /P /AllOn", True),
            "AnyOffMixed": (b"/OCGs [10 0 R 11 0 R] /P /AnyOff", True),
            "AnyOffOn": (b"/OCGs [11 0 R] /P /AnyOff", False),
            "AllOffMixed": (b"/OCGs [10 0 R 11 0 R] /P /AllOff", False),
            "AllOffOff": (b"/OCGs 10 0 R /P /AllOff", True),
            "Empty": (b"/OCGs [null 99 0 R] /P /AllOn", True),
            "NotOn": (b"/VE [/Not 11 0 R]", False),
            "NotOff": (b"/VE [/Not 10 0 R]", True),
            "OrMixed": (b"/VE [/Or 10 0 R 11 0 R]", True),
            "Nested": (b"/VE [/And 11 0 R [/Or 10 0 R [/Not 11 0 R]]]", False),
            "Preferred": (b"/OCGs 10 0 R /VE [/And 11 0 R]", True),
        }
        extra, targets = {}, {}
        for number, (word, (entries, _)) in enumerate(policies.items(), start=20):
            extra[number] = membership(entries)
            targets[word] = b"%d 0 R" % number
        wanted = {word for word, (_, visible) in policies.items() if visible}
        self.assertEqual(wanted, self.shown(targets, b"/OFF [10 0 R]", extra))

    def test_inverted_layer_is_hidden_while_every_group_is_on(self):
        targets = {"Draft": membership(b"/OCGs 11 0 R /P /AllOff"), "Final": ON}
        self.assertEqual({"Final"}, self.shown(targets, b""))

    def test_file_formats(self):
        targets = {"First": OFF, "Second": ON}
        objects = with_forms(targets, b"/OFF [10 0 R]")
        prefix = b"HTTP/1.1 200 OK\r\nServer: test\r\n\r\n"
        old = classic(with_forms(targets, b"/OFF [11 0 R]"))
        for name, data in {
            "classic": classic(objects),
            "packed": packed(objects),
            "junk": classic(objects, prefix=prefix, base=len(prefix)),
            "junk with absolute offsets": classic(objects, prefix=prefix),
            "updated": updated(old, {1: objects[1]}, max(objects) + 1),
            "identified": classic(objects, b"/ID [<01> <02>]"),
        }.items():
            with self.subTest(name):
                self.assertEqual(["Second"], self.words(data))

    def test_prefixed_truncated_header(self):
        prefix = b"12345678"
        output = self.path.with_name("result.png")
        extract = ("extract-image", "--page", 1, "--image", 1, "--output", output)
        for header in (b"%PDF-", b"%PDF-1", b"%PDF-1.", b"%PDF-1.7"):
            data = prefix + header
            self.path.write_bytes(data)
            for args in (("text",), extract):
                with self.subTest(header=header, command=args[0]):
                    result = self.run_reader(*args)
                    self.assertEqual(3, result.returncode, result.stderr)
                    self.assertEqual(b"invalid_document\n", result.stderr)
                    self.assertEqual(b"", result.stdout)
                    self.assertEqual(data, self.path.read_bytes())
                    self.assertEqual([self.path], list(self.path.parent.iterdir()))

        objects = layered(SHOWN + place(1, b"Pic"), resources=b"/XObject << /Pic 20 0 R >>",
                          extra={20: image(b"\x00\xff\x00")})
        valid = classic(objects, prefix=prefix)
        self.assertEqual(["VISIBLE", "WORDS"], self.words(valid))
        result = self.run_reader(*extract)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(valid, self.path.read_bytes())

    def test_hidden_content_inside_a_visible_form(self):
        # The visible form also draws itself in its resources, which must not loop.
        inner = b"/Font << /F1 3 0 R >> /XObject << /In 21 0 R /Same 20 0 R >>"
        outer = stream(
            b"/Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources << %s >>" % inner,
            b"BT /F1 12 Tf (Outer) Tj ET q 1 0 0 1 0 -40 cm /In Do Q",
        )
        extra = {20: outer, 21: form(b"Inner", b"/OC 10 0 R")}
        data = layered(place(1, b"Fx"), resources=b"/XObject << /Fx 20 0 R >>", extra=extra)
        self.assertEqual(["Outer"], self.words(classic(data)))

    def test_inherited_resources(self):
        objects = with_forms({"First": OFF, "Second": ON}, b"/OFF [10 0 R]")
        shared = objects[4].split(b"/Resources ", 1)[1].split(b" /Contents")[0]
        objects[2] = b"<< /Type /Pages /Count 1 /Kids [4 0 R] /Resources %s >>" % shared
        objects[4] = b"<< %s /Contents 5 0 R >>" % PAGE
        self.assertEqual(["Second"], self.words(classic(objects)))

    def test_hidden_images_are_not_listed_or_extracted(self):
        extra = {20: image(b"\xff\x00\x00", b"/OC 10 0 R"), 21: image(b"\x00\xff\x00")}
        content = b"q 600 0 0 700 0 0 cm /Red Do Q q 90 0 0 60 72 400 cm /Green Do Q\n"
        names = b"/XObject << /Red 20 0 R /Green 21 0 R >>"
        data = classic(layered(content, resources=names, extra=extra))
        found = json.loads(self.read(data, "images"))["pages"][0]["images"]
        self.assertEqual([[72000, 332000, 162000, 392000]], [item["bounds"] for item in found])

        output = self.path.with_name("result.png")
        target = ("--page", 1, "--output", output, "--image")
        first = self.run_reader("extract-image", *target, 1)
        self.assertEqual(0, first.returncode, first.stderr)
        raw = output.read_bytes()
        start = raw.index(b"IDAT") + 4
        size = int.from_bytes(raw[start - 8 : start - 4], "big")
        self.assertEqual(b"\x00\xff\x00", zlib.decompress(raw[start : start + size])[1:4])
        output.unlink()
        second = self.run_reader("extract-image", *target, 2)
        self.assertEqual(3, second.returncode, second.stderr)
        self.assertFalse(output.exists())

    def test_a_page_of_hidden_scans_is_empty(self):
        extra = {20: image(b"\x80\x80\x80", b"/OC 10 0 R")}
        content = b"q 612 0 0 792 0 0 cm /Scan Do Q\n"
        data = layered(content, resources=b"/XObject << /Scan 20 0 R >>", extra=extra)
        page = json.loads(self.read(classic(data), "classify"))["pages"][0]
        self.assertEqual(("empty", []), (page["kind"], page["ocr"]))


class UncheckedLayerTest(LayerCase):
    """Reading goes on with one warning when the layers cannot be checked."""

    def test_unreadable_layers_warn_once(self):
        objects = layered(SHOWN)
        good = classic(objects)
        damaged = dict(objects)
        damaged[1] = objects[1].replace(b"/OFF [10 0 R]", b"/OFF 7")
        deep = b"[/Not " * 60 + b"10 0 R" + b"]" * 60
        nested = with_forms({"Word": b"20 0 R"}, b"", {20: membership(b"/VE " + deep)})
        for name, data, wanted in [
            ("bad list", classic(damaged), ["VISIBLE", "WORDS"]),
            ("bad table", good.replace(b"startxref\n", b"startxref\n9"), ["VISIBLE", "WORDS"]),
            ("encrypted", encrypted(objects), ["VISIBLE", "WORDS"]),
            ("too deep", classic(nested), ["Word"]),
            # The catalog is inside an encrypted object stream.
            ("encrypted catalog", packed(objects, *security()), ["VISIBLE", "WORDS"]),
            # The catalog is inside an object stream with a filter that only PDFium can decode.
            ("unusual filter", packed(objects, coding=ASCII85), ["VISIBLE", "WORDS"]),
        ]:
            with self.subTest(name):
                self.assertEqual(wanted, self.words(data, stderr=WARNING))

    def test_extracting_from_unreadable_layers_warns(self):
        names, content = b"/XObject << /Red 20 0 R >>", b"q 90 0 0 60 72 400 cm /Red Do Q\n"
        data = layered(content, b"/OFF 7", names, {20: image(b"\xff\x00\x00", b"/OC 10 0 R")})
        self.path.write_bytes(classic(data))
        output = self.path.with_name("result.png")
        result = self.run_reader("extract-image", "--page", 1, "--image", 1, "--output", output)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(1, result.stderr.count(WARNING))
        self.assertTrue(output.exists())

    def test_damaged_file_with_packed_catalog_warns(self):
        data = packed(layered(SHOWN)).replace(b"startxref\n", b"startxref\n9")
        self.read(data, "text", stderr=WARNING)

    def test_files_without_layers_never_warn(self):
        plain = layered(SHOWN)
        plain[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        good = classic(plain)
        for name, data in {
            "good": good,
            "packed": packed(plain),
            "damaged": good.replace(b"startxref\n", b"startxref\n9"),
            "encrypted": encrypted(plain),
        }.items():
            with self.subTest(name):
                self.assertEqual(["VISIBLE", "WORDS"], self.words(data))

    def test_a_file_cannot_name_a_shown_layer_as_hidden(self):
        """The name that marks hidden layers in memory differs for every file."""
        name = b"<< /Type /OCG /Name (bloodypdf:hidden-layer) >>"
        content = b"/OC /Mine BDC " + SHOWN + b" EMC"
        shown = layered(content, b"", b"/Properties << /Mine 11 0 R >>", {11: name})
        plain = {**shown, 1: b"<< /Type /Catalog /Pages 2 0 R >>"}
        beside_hidden = layered(content + b" /OC /Off BDC " + SECRET + b" EMC", b"/OFF [10 0 R]",
                                b"/Properties << /Mine 11 0 R /Off 10 0 R >>", {11: name})
        for label, objects in {"on": shown, "no layers": plain, "beside": beside_hidden}.items():
            with self.subTest(label):
                self.assertEqual(["VISIBLE", "WORDS"], self.words(classic(objects)))

    def test_file_at_the_size_limit_is_still_read(self):
        objects = with_forms({"First": OFF, "Second": ON}, b"/OFF [10 0 R]")
        objects[90] = stream(b"", b"")
        room = MAX_INPUT_BYTES - len(classic(objects))
        # The length and the table offset take 8 and 5 digits more than before.
        for digits in range(8, 24):
            objects[90] = stream(b"", bytes(room - digits))
            data = classic(objects)
            if len(data) == MAX_INPUT_BYTES:
                break
        self.assertEqual(MAX_INPUT_BYTES, len(data))
        self.path.write_bytes(data)
        result = self.run_reader("text")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(b"Second", result.stdout)
        # Hidden content may only appear together with the warning.
        self.assertEqual(b"First" in result.stdout, WARNING == result.stderr)


class HiddenMarkTest(LayerCase):
    """Page content inside a marked sequence that names a hidden layer."""

    def marked(self, content, properties=b"/MC0 10 0 R /MC1 11 0 R", resources=b"", extra=None):
        names = b"/Properties << %s >> %s" % (properties, resources)
        return classic(layered(SHOWN + content + CAFE, resources=names, extra=extra))

    def assert_visible_only(self, data):
        text = self.read(data, "text")
        self.assertEqual(3, text.count("Café"))
        self.assertIn("VISIBLE WORDS", text)
        self.assertNotIn("INTERNAL", text)
        self.assertEqual(0, self.hits(data, "INTERNAL"))
        self.assertEqual(3, self.hits(data, "Café"))
        for command in ("markdown", "words", "tables"):
            self.assertNotIn("INTERNAL", self.read(data, command))

    def test_hidden_text(self):
        self.assert_visible_only(self.marked(b"/OC /MC0 BDC\n" + SECRET + b"EMC\n"))

    def test_hidden_clip_over_the_size_limit(self):
        lines = b"".join(b"%d %d l\n" % (n % 600, n % 790) for n in range(70_000))
        content = b"/OC /MC0 BDC q 0 0 m\n" + lines + b"h W n\n" + SECRET + b"Q EMC\n"
        self.assert_visible_only(self.marked(content))

    def test_same_name_keeps_the_visible_layer(self):
        shown = b"BT /F1 12 Tf 72 650 Td (Public) Tj ET\n"
        data = self.marked(b"/OC /MC0 BDC\n" + SECRET + b"EMC\n/OC /MC1 BDC\n" + shown + b"EMC\n")
        self.assert_visible_only(data)
        self.assertEqual(1, self.hits(data, "Public"))

    def test_nested_marks(self):
        for before in [
            b"/OC /MC0 BDC /OC /MC1 BDC\n",
            b"/OC /MC1 BDC /OC /MC0 BDC\n",
            b"/OC /MC0 BDC /Span << /MCID 0 >> BDC\n",
        ]:
            with self.subTest(before=before):
                self.assert_visible_only(self.marked(before + SECRET + b"EMC EMC\n"))

    def test_membership_dictionaries(self):
        secret = b"/OC /MC2 BDC\n" + SECRET + b"EMC\n"
        rule = membership(b"/OCGs [10 0 R 11 0 R] /P /AllOn")
        self.assert_visible_only(self.marked(secret, b"/MC2 20 0 R", extra={20: rule}))
        self.assert_visible_only(self.marked(secret, b"/MC2 " + rule))

    def test_marks_inside_a_form(self):
        body = b"/OC /MC0 BDC\n" + SECRET + b"EMC\n"
        head = b"/Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources"
        fonts = b"/Font << /F1 3 0 R >> /Properties << /MC0 %s >>"
        for target in (OFF, membership(b"/OCGs 10 0 R")):
            with self.subTest(target=target):
                fx = stream(head + b" << " + fonts % target + b" >>", body)
                names = b"/XObject << /Fx 20 0 R >>"
                data = self.marked(b"/Fx Do\n", resources=names, extra={20: fx})
                self.assert_visible_only(data)

    def test_hidden_image_is_no_scan(self):
        content = b"/OC /MC0 BDC q 612 0 0 792 0 0 cm /Scan Do Q EMC\n"
        names = b"/Properties << /MC0 10 0 R >> /XObject << /Scan 20 0 R >>"
        data = classic(layered(content, resources=names, extra={20: image(b"\x80\x80\x80")}))
        page = json.loads(self.read(data, "classify"))["pages"][0]
        self.assertEqual(("empty", []), (page["kind"], page["ocr"]))
        self.assertEqual([], json.loads(self.read(data, "images"))["pages"][0]["images"])


if __name__ == "__main__":
    unittest.main()
