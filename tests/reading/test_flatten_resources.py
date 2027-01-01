"""End to end test that forms flatten writes resources shared by several pages only once.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_form_inventory import references
from test_forms_fill import HELVETICA, appended_objects
from test_forms_flatten import (
    CONTENTS,
    INDIRECT_RESOURCES,
    NAMED_REFERENCE,
    REFERENCE,
    STREAM,
    XOBJECTS,
    decode_name,
    form_xobject,
    latest_objects,
    page_resources,
    painted_bounds,
    painted_names,
    stream_object,
)
from test_inspection import TIMEOUT_SECONDS, build_pdf, cli_path

INPUT = "input form.pdf"
OUTPUT = "flat form.pdf"

# Object numbers in the fixture. Each page has one widget, appearance and content stream.
PAGE_TREE = 2
SHARING_PAGES = (3, 4, 5)
OWN_PAGE = 6
PAGES = (*SHARING_PAGES, OWN_PAGE)
FORM, RESOURCES, FONT = 7, 8, 9
LOGO, MARK, OTHER_LOGO = 10, 11, 12
WIDGETS = {page: page + 10 for page in PAGES}
APPEARANCES = {page: page + 14 for page in PAGES}
STREAMS = {page: page + 18 for page in PAGES}

RECTS = {page: [20 * page, 100, 20 * page + 10, 130] for page in PAGES}
BOX = [0, 0, 10, 10]


def fixture():
    """Three pages inherit one indirect resource dictionary and the fourth has its own.

    The shared dictionary already uses the name BPForm1. The fourth page gives the name Logo
    to another object, so its resources cannot be merged with the shared ones.
    """

    def page_object(page):
        own = f"/Resources << /XObject << /Logo {OTHER_LOGO} 0 R >> >>" if page == OWN_PAGE else ""
        return (
            f"<< /Type /Page /Parent {PAGE_TREE} 0 R {own}"
            f" /Contents {STREAMS[page]} 0 R /Annots [{WIDGETS[page]} 0 R] >>"
        )

    def checked_box(page):
        rect = " ".join(map(str, RECTS[page]))
        return (
            f"<< /Type /Annot /Subtype /Widget /F 4 /P {page} 0 R /Rect [{rect}]"
            f" /FT /Btn /T (box{page}) /V /Yes /AS /Yes"
            f" /AP << /N << /Yes {APPEARANCES[page]} 0 R >> >> >>"
        )

    def square(content):
        return form_xobject("/BBox [0 0 10 10] /Resources << >>", content)

    return build_pdf(
        [
            f"<< /Type /Catalog /Pages {PAGE_TREE} 0 R /AcroForm {FORM} 0 R >>",
            f"<< /Type /Pages /Kids [{references(PAGES)}] /Count {len(PAGES)}"
            f" /MediaBox [0 0 200 200] /Resources {RESOURCES} 0 R >>",
            *map(page_object, PAGES),
            f"<< /Fields [{references(WIDGETS.values())}] >>",
            f"<< /Font << /Helv {FONT} 0 R >>"
            f" /XObject << /Logo {LOGO} 0 R /BPForm1 {MARK} 0 R >> >>",
            HELVETICA,
            square("1 0 0 rg 0 0 10 10 re f"),
            square("0 1 0 rg 0 0 10 10 re f"),
            square("0 0 1 rg 0 0 10 10 re f"),
            *map(checked_box, PAGES),
            *(square(f"0.{page} g 0 0 {page} 10 re f") for page in PAGES),
            *(stream_object("", "/Logo Do /BPForm1 Do") for _ in SHARING_PAGES),
            stream_object("", "/Logo Do"),
        ]
    )


class FlattenResourcesTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def flatten(self, source):
        """Flattens in a new directory, checks the source and returns the output bytes."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / INPUT).write_bytes(source)
        result = subprocess.run(
            [str(self.cli), "forms", "flatten", INPUT, "--out", OUTPUT, "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["outcome"], "saved")
        self.assertEqual((directory / INPUT).read_bytes(), source, "the source changed")
        flat = (directory / OUTPUT).read_bytes()
        self.assertTrue(flat.startswith(source), "the original bytes were not kept")
        return flat

    def xobjects(self, resources):
        """Maps the decoded XObject names in a resource dictionary to object numbers."""
        found = XOBJECTS.search(resources)
        self.assertIsNotNone(found, "the resources have no XObject entries")
        entries = NAMED_REFERENCE.findall(found[1])
        names = {decode_name(name): int(number) for name, number in entries}
        self.assertEqual(len(names), len(entries), "resource names collide")
        return names

    def painted(self, objects, page):
        """Lists the name and matrix of each XObject that the page paints, in order."""
        contents = CONTENTS.search(objects[page])
        self.assertIsNotNone(contents, "the page has no contents")
        streams = [STREAM.search(objects[int(n)])[1] for n in REFERENCE.findall(contents[1])]
        return list(painted_names(b"\n".join(streams)))

    def test_inherited_resources_are_merged_once(self):
        source = fixture()
        flat = self.flatten(source)
        objects = latest_objects(flat)

        # A page without its own entry still inherits the resources of the page tree.
        owners = {
            page: page if b"/Resources" in objects[page] else PAGE_TREE for page in SHARING_PAGES
        }
        shared = [INDIRECT_RESOURCES.search(objects[owner]) for owner in owners.values()]
        self.assertTrue(all(shared), "a page does not use indirect resources")
        self.assertEqual(len({int(match[1]) for match in shared}), 1, "resources are not shared")

        merged = objects[int(shared[0][1])]
        self.assertRegex(merged, rb"/Helv\s+%d\s+0\s+R\b" % FONT)
        shared_names = self.xobjects(merged)
        self.assertEqual(shared_names.get(b"Logo"), LOGO)
        self.assertEqual(shared_names.get(b"BPForm1"), MARK)
        own_names = self.xobjects(page_resources(objects, OWN_PAGE))
        self.assertEqual(own_names.get(b"Logo"), OTHER_LOGO)

        placements = []
        for page in PAGES:
            with self.subTest(page=page):
                names = own_names if page == OWN_PAGE else shared_names
                originals = [OTHER_LOGO] if page == OWN_PAGE else [LOGO, MARK]
                painted = self.painted(objects, page)
                self.assertEqual(
                    [
                        (names.get(name), painted_bounds(objects[names[name]], matrix))
                        for name, matrix in painted
                    ],
                    [*((number, BOX) for number in originals), (APPEARANCES[page], RECTS[page])],
                )
                if page != OWN_PAGE:
                    placements.append(painted[-1][0])
        self.assertEqual(len(set(placements)), len(SHARING_PAGES), "placements share a name")

        # Writing the merged dictionary again for each page would repeat these references.
        added = b"\n".join(appended_objects(source, flat).values())
        written = [int(number) for number in REFERENCE.findall(added)]
        for number in (LOGO, MARK, FONT):
            self.assertEqual(written.count(number), 1, f"object {number} is referenced again")


if __name__ == "__main__":
    unittest.main()
