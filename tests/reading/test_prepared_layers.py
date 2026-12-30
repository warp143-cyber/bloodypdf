"""End to end tests for the optional content groups, or layers, that prepare --pages keeps.

BLOODYPDF_CLI must name the executable under test. A missing value is an error, not a skip.
"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_inspection import INVALID_INPUT, TIMEOUT_SECONDS, cli_path
from test_layers import PAGE_LAYERS, group_refs, layer_states, layered_pdf, page_layers
from test_preservation import Document
from test_split_bookmarks import marker, page_markers

FIRST = "first input.pdf"
SECOND = "second input.pdf"
OUTPUT = "prepared file.pdf"
# Pages 2 and 4 use every group except Shared. Each value is (visible, locked).
SELECTED_STATES = {"Front": (False, False), "Back": (True, False), "Secret": (False, True)}
SELECTED_LAYERS = [PAGE_LAYERS[1], PAGE_LAYERS[3]]


def numbered(name, use):
    """Returns the expected name of a layer in the given use of its input, counted from 1."""
    return name if use == 1 else f"{name} ({use})"


class PreparedLayersTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.cli = cli_path()

    def run_prepare(self, sources, *selections):
        """Runs in a new directory and checks that the sources are unchanged.

        Sources map file names to content. Each selection is a (pages, file name) pair.
        """
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        for name, data in sources.items():
            (directory / name).write_bytes(data)
        inputs = [arg for pages, name in selections for arg in ("--pages", pages, name)]
        result = subprocess.run(
            [str(self.cli), "prepare", *inputs, "--output", OUTPUT, "--json"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        for name, data in sources.items():
            self.assertEqual((directory / name).read_bytes(), data)
        return directory, result

    def prepare(self, sources, *selections):
        """Returns the warnings and the content of the saved file."""
        directory, result = self.run_prepare(sources, *selections)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        found = json.loads(result.stdout)
        self.assertEqual(found["outcome"], "saved")
        self.assertEqual({path.name for path in directory.iterdir()}, {*sources, OUTPUT})
        return found["warnings"], (directory / OUTPUT).read_bytes()

    def check_refused(self, sources, *selections):
        """Checks that the call fails as invalid input and leaves only the sources."""
        directory, result = self.run_prepare(sources, *selections)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, INVALID_INPUT, output)
        found = json.loads(result.stdout or result.stderr)
        self.assertNotEqual(found["outcome"], "saved")
        self.assertEqual({path.name for path in directory.iterdir()}, set(sources))

    def check_renaming(self, warnings, expected):
        """Checks whether any warning reports renamed layers."""
        self.assertEqual(any("renamed" in item for item in warnings), expected, warnings)

    def check_output(self, data, pages, states, layers):
        """Checks the source page numbers, the default states and the layers of each page."""
        self.assertEqual(page_markers(data), [marker(page) for page in pages])
        document = Document(data)
        self.assertEqual(layer_states(document), states)
        self.assertEqual(page_layers(document), layers)
        # One group per name, and no unlisted group left as a stored object.
        properties = document.get(document.catalog["OCProperties"])
        listed = document.get(properties["OCGs"])
        self.assertEqual(len(listed), len(states))
        self.assertEqual(document.stored("Type", "OCG"), set(listed))
        # Viewers offer a control only for the groups in the display order.
        order = document.get(document.get(properties["D"])["Order"])
        self.assertEqual(order, listed)

    def unlocked(self, source):
        """Returns the source with its list of locked layers disabled."""
        self.assertEqual(source.count(b"/Locked"), 1)
        # The equal length keeps every xref offset valid.
        return source.replace(b"/Locked", b"/Lockez")

    def labelled(self, source, prefix):
        """Returns the source with decimal page labels that start with the prefix."""
        self.assertNotIn(b"/PageLabels", source)
        self.assertEqual(source.count(b"/OCProperties"), 1)
        entry = f"/PageLabels << /Nums [0 << /S /D /P ({prefix}) >>] >> ".encode("ascii")
        position = source.index(b"/OCProperties")
        table = source.rindex(b"\nxref")

        def moved(match):
            offset = int(match[0])
            if offset > position:
                offset += len(entry)
            return b"%0*d" % (len(match[0]), offset)

        # The entry moves everything after it, including the xref table itself.
        offsets = rb"(?<=startxref\n)\d+|\d{10}(?= \d{5} n)"
        tail = re.sub(offsets, moved, source[table:])
        result = source[:position] + entry + source[position:table] + tail
        document = Document(result)
        expected = [f"{prefix}{page}" for page in range(1, len(document.pages) + 1)]
        self.assertEqual(document.labels(), expected)
        return result

    def test_selected_pages_keep_only_their_layers(self):
        cases = {
            "listed states": layered_pdf(),
            "base state off": layered_pdf(off=(), settings="/BaseState /OFF"),
        }
        for label, source in cases.items():
            with self.subTest(label):
                _, data = self.prepare({FIRST: source}, ("2,4", FIRST))
                self.check_output(data, [2, 4], SELECTED_STATES, SELECTED_LAYERS)

    def test_advanced_settings_are_reported(self):
        plain, _ = self.prepare({FIRST: layered_pdf()}, ("2,4", FIRST))
        source = layered_pdf(settings=f"/RBGroups [{group_refs('Front', 'Back')}]")
        warnings, _ = self.prepare({FIRST: source}, ("2,4", FIRST))
        added = [item for item in warnings if item not in plain]
        self.assertTrue(any("layer" in item for item in added), warnings)

    def test_merge_combines_distinct_layers_in_input_order(self):
        sources = {FIRST: layered_pdf(back="Rear"), SECOND: layered_pdf()}
        warnings, data = self.prepare(sources, ("4", FIRST), ("2", SECOND))
        self.check_renaming(warnings, False)
        states = {"Rear": (True, False), "Secret": (False, True), "Front": (False, False)}
        layers = [{"Foo": "Rear", "Bar": "Secret"}, {"Foo": "Front"}]
        self.check_output(data, [4, 2], states, layers)

    def test_repeated_input_gets_independent_layers(self):
        uses = (1, 2, 3)
        warnings, data = self.prepare({FIRST: layered_pdf()}, *[("1,2,4", FIRST)] * len(uses))
        self.check_renaming(warnings, True)
        originals = {"Shared": (True, True), **SELECTED_STATES}
        states = {
            numbered(name, use): state for use in uses for name, state in originals.items()
        }
        layers = [
            {key: numbered(name, use) for key, name in page.items()}
            for use in uses
            for page in (PAGE_LAYERS[0], *SELECTED_LAYERS)
        ]
        self.check_output(data, [1, 2, 4] * len(uses), states, layers)

    def test_renaming_skips_original_names_of_later_inputs(self):
        sources = {FIRST: layered_pdf(), SECOND: layered_pdf(back="Back (2)")}
        warnings, data = self.prepare(sources, ("4", FIRST), ("4", FIRST), ("4", SECOND))
        self.check_renaming(warnings, True)
        layers = [
            {"Foo": "Back", "Bar": "Secret"},
            {"Foo": "Back (3)", "Bar": "Secret (2)"},
            {"Foo": "Back (2)", "Bar": "Secret (3)"},
        ]
        states = {}
        for page in layers:
            states[page["Foo"]] = SELECTED_STATES["Back"]
            states[page["Bar"]] = SELECTED_STATES["Secret"]
        self.check_output(data, [4, 4, 4], states, layers)

    def test_unlisted_layer_with_the_name_of_a_hidden_layer_is_refused(self):
        source = layered_pdf()
        self.assertEqual(source.count(b"/OCProperties"), 1)
        # The equal length keeps every xref offset valid.
        unlisted = source.replace(b"/OCProperties", b"/OCPropertiez")
        selections = (("2", FIRST), ("2", SECOND))
        # The intact pair is accepted, so only the missing group list can explain the refusal.
        _, data = self.prepare({FIRST: source, SECOND: source}, *selections)
        states = {"Front": (False, False), "Front (2)": (False, False)}
        self.check_output(data, [2, 2], states, [{"Foo": "Front"}, {"Foo": "Front (2)"}])
        self.check_refused({FIRST: source, SECOND: unlisted}, *selections)

    def test_conflicting_defaults_of_unused_layers_are_ignored(self):
        sources = {
            FIRST: layered_pdf(),
            SECOND: layered_pdf(on=("Shared", "Back", "Front"), off=("Secret",)),
        }
        # Both inputs define Front with different defaults, but only the first one uses it.
        warnings, data = self.prepare(sources, ("2", FIRST), ("1", SECOND))
        self.check_renaming(warnings, False)
        states = {"Front": (False, False), "Shared": (True, True)}
        self.check_output(data, [2, 1], states, [PAGE_LAYERS[1], PAGE_LAYERS[0]])

    def test_conflicting_defaults_stay_independent_in_both_orders(self):
        opposite = layered_pdf(on=("Shared", "Front", "Secret"), off=("Back",))
        shown = {"Front": (True, False), "Back": (False, False), "Secret": (True, True)}
        cases = {
            "visibility": (opposite, shown),
            "lock": (self.unlocked(layered_pdf()), {**SELECTED_STATES, "Secret": (False, False)}),
            "visibility and lock": (self.unlocked(opposite), {**shown, "Secret": (True, False)}),
        }
        for label, (other, other_states) in cases.items():
            sources = {FIRST: layered_pdf(), SECOND: other}
            originals = {FIRST: SELECTED_STATES, SECOND: other_states}
            for name, states in originals.items():
                with self.subTest(label, alone=name):
                    _, data = self.prepare(sources, ("2,4", name))
                    self.check_output(data, [2, 4], states, SELECTED_LAYERS)
            for order in ((FIRST, SECOND), (SECOND, FIRST)):
                with self.subTest(label, order=order):
                    warnings, data = self.prepare(sources, *(("2,4", name) for name in order))
                    self.check_renaming(warnings, True)
                    states = {
                        numbered(layer, use): state
                        for use, name in enumerate(order, 1)
                        for layer, state in originals[name].items()
                    }
                    layers = [
                        {key: numbered(layer, use) for key, layer in page.items()}
                        for use in (1, 2)
                        for page in SELECTED_LAYERS
                    ]
                    self.check_output(data, [2, 4, 2, 4], states, layers)

    def test_page_labels_keep_conflicting_layer_states(self):
        """Labels make prepare write the catalog again after the layers are restored."""
        opposite = layered_pdf(on=("Shared", "Front", "Secret"), off=("Back",))
        sources = {
            FIRST: self.labelled(layered_pdf(), "A-"),
            SECOND: self.labelled(self.unlocked(opposite), "B-"),
        }
        originals = {
            FIRST: SELECTED_STATES,
            SECOND: {"Front": (True, False), "Back": (False, False), "Secret": (True, False)},
        }
        prefixes = {FIRST: "A-", SECOND: "B-"}
        for order in ((FIRST, SECOND, FIRST), (SECOND, FIRST, SECOND)):
            with self.subTest(order=order):
                warnings, data = self.prepare(sources, *(("2,4", name) for name in order))
                self.check_renaming(warnings, True)
                states = {
                    numbered(layer, use): state
                    for use, name in enumerate(order, 1)
                    for layer, state in originals[name].items()
                }
                layers = [
                    {key: numbered(layer, use) for key, layer in page.items()}
                    for use in range(1, len(order) + 1)
                    for page in SELECTED_LAYERS
                ]
                self.check_output(data, [2, 4] * len(order), states, layers)
                # The first catalog holds only layers, so labels prove the second one was written.
                labels = [f"{prefixes[name]}{page}" for name in order for page in (2, 4)]
                self.assertEqual(Document(data).labels(), labels)

    def test_ambiguous_layers_within_one_source_are_refused(self):
        # The hidden Front and the visible Back share a name in the ambiguous input.
        sources = {FIRST: layered_pdf(back="Front"), SECOND: layered_pdf()}
        # A distinct name is accepted, so only the shared name can explain the refusal.
        _, data = self.prepare({FIRST: layered_pdf(back="Rear")}, ("2,4", FIRST))
        states = {"Front": (False, False), "Rear": (True, False), "Secret": (False, True)}
        self.check_output(data, [2, 4], states, [{"Foo": "Front"}, {"Foo": "Rear", "Bar": "Secret"}])
        for names in ((FIRST,), (FIRST, SECOND), (SECOND, FIRST)):
            with self.subTest(names=names):
                self.check_refused(sources, *(("2,4", name) for name in names))


if __name__ == "__main__":
    unittest.main()
