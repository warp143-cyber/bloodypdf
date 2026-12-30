"""End to end tests for the optional content groups, or layers, that split --before keeps.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, build_pdf, cli_path
from test_preservation import SOURCE, Document, decode_text
from test_split_bookmarks import marker, page_markers

OUTPUT = "layer parts"
GROUPS = {"Shared": 11, "Front": 12, "Back": 13, "Secret": 14}
# The same resource name leads to different groups, so a mix-up between pages is visible.
PAGE_LAYERS = (
    {"Foo": "Shared"},
    {"Foo": "Front"},
    {"Foo": "Shared"},
    {"Foo": "Back", "Bar": "Secret"},
)
# Each value is (visible, locked).
FIRST_STATES = {"Shared": (True, True), "Front": (False, False)}
SECOND_STATES = {"Shared": (True, True), "Back": (True, False), "Secret": (False, True)}


def group_refs(*names):
    return "[" + " ".join(f"{GROUPS[name]} 0 R" for name in names) + "]"


def layered_pdf(
    on=("Shared", "Back"), off=("Front", "Secret"), settings="", properties="", back="Back"
):
    """Four pages with marked content. Settings extend /D and properties /OCProperties."""
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R /OCProperties << /OCGs {group_refs(*GROUPS)}"
        f" /D << /ON {group_refs(*on)} /OFF {group_refs(*off)}"
        f" /Locked {group_refs('Shared', 'Secret')} {settings} >> {properties} >> >>",
        "<< /Type /Pages /Kids [3 0 R 4 0 R 5 0 R 6 0 R] /Count 4 >>",
    ]
    for number, layers in enumerate(PAGE_LAYERS, start=1):
        names = " ".join(f"/{key} {GROUPS[name]} 0 R" for key, name in layers.items())
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font"
            " << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"
            f" /Properties << {names} >> >> /Contents {6 + number} 0 R >>"
        )
    for number, layers in enumerate(PAGE_LAYERS, start=1):
        content = f"/OC /Foo BDC BT /F1 12 Tf 20 100 Td ({marker(number)}) Tj ET EMC"
        if "Bar" in layers:
            content += " /OC /Bar BDC 10 10 20 20 re f EMC"
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    for name in ("Shared", "Front", back, "Secret"):
        objects.append(f"<< /Type /OCG /Name ({name}) >>")
    return build_pdf(objects)


def group_name(part, reference):
    return decode_text(part.get(part.get(reference)["Name"]))


def layer_states(part):
    """Maps each listed group name to its default (visible, locked) state."""
    properties = part.get(part.catalog["OCProperties"])
    groups = part.get(properties["OCGs"])
    config = part.get(properties["D"])
    on, off, locked = (part.get(config.get(key)) or [] for key in ("ON", "OFF", "Locked"))
    base_visible = part.get(config.get("BaseState", "ON")) == "ON"
    return {
        group_name(part, group): (
            group in on or (base_visible and group not in off),
            group in locked,
        )
        for group in groups
    }


def page_layers(part):
    """Returns the resource name to group name mapping of each page."""
    found = []
    for page in part.pages:
        resources = part.get(part.get(page)["Resources"])
        names = part.get(resources["Properties"])
        found.append({key: group_name(part, group) for key, group in names.items()})
    return found


class LayersTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_split(self, data):
        """Splits before page 3 in a new directory and checks that the source is unchanged."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        (directory / SOURCE).write_bytes(data)
        result = subprocess.run(
            [str(self.cli), "split", SOURCE, "--before", "3", "--output-dir", OUTPUT, "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        self.assertEqual((directory / SOURCE).read_bytes(), data)
        return directory, result

    def split(self, data):
        """Returns the warnings and both parts in page order."""
        directory, result = self.run_split(data)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(found["outcome"], "saved")
        files = sorted(
            (path.read_bytes() for path in (directory / OUTPUT).iterdir()), key=page_markers
        )
        self.assertEqual(
            [page_markers(item) for item in files],
            [[marker(1), marker(2)], [marker(3), marker(4)]],
        )
        return found["warnings"], [Document(item) for item in files]

    def check_layers(self, data):
        _, parts = self.split(data)
        expected = ((FIRST_STATES, PAGE_LAYERS[:2]), (SECOND_STATES, PAGE_LAYERS[2:]))
        for number, (part, (states, layers)) in enumerate(zip(parts, expected), start=1):
            with self.subTest(part=number):
                self.assertEqual(layer_states(part), states)
                self.assertEqual(page_layers(part), list(layers))
                # A group of the other part must not survive as a stored object either.
                listed = part.get(part.get(part.catalog["OCProperties"])["OCGs"])
                self.assertEqual(len(listed), len(states))
                self.assertEqual(part.stored("Type", "OCG"), set(listed))

    def test_parts_keep_their_own_layers_and_states(self):
        order = f"/Order {group_refs(*GROUPS)}"
        self.check_layers(layered_pdf(settings=order))

    def test_base_state_off_hides_unlisted_layers(self):
        self.check_layers(layered_pdf(off=(), settings="/BaseState /OFF"))

    def test_advanced_settings_are_reported(self):
        plain, _ = self.split(layered_pdf())
        cases = {
            "radio groups": {"settings": f"/RBGroups [{group_refs('Shared', 'Front')}]"},
            "other configurations": {"properties": "/Configs [<< /Name (Print) >>]"},
        }
        for label, options in cases.items():
            with self.subTest(label):
                warnings, _ = self.split(layered_pdf(**options))
                added = [item for item in warnings if item not in plain]
                self.assertTrue(any("layer" in item for item in added), warnings)

    def test_ambiguous_layers_are_refused_without_output(self):
        usage = f"<< /Event /View /Category [/View] /OCGs {group_refs('Shared')} >>"
        cases = {
            "duplicate names": layered_pdf(back="Shared"),
            "both on and off": layered_pdf(off=("Front", "Secret", "Back")),
            "automatic states": layered_pdf(settings=f"/AS [{usage}]"),
        }
        for label, data in cases.items():
            with self.subTest(label):
                directory, result = self.run_split(data)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, INVALID_INPUT, output)
                self.assertNotEqual(json.loads(result.stdout or result.stderr)["outcome"], "saved")
                self.assertEqual([path.name for path in directory.iterdir()], [SOURCE])


if __name__ == "__main__":
    unittest.main()
