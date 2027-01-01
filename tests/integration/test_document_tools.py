"""Exercise the installed Document Tools window and real CLI on a graphical desktop."""
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SAMPLE = Path(__file__).resolve().parents[2] / "examples" / "onboarding"


class DocumentToolsTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from bloodypdf_protection.desktop import App

        self.temp = tempfile.TemporaryDirectory(prefix="tools trial ")
        self.addCleanup(self.temp.cleanup)
        # Use a separate home so the onboarding exercise cannot touch real documents.
        self.home = Path(self.temp.name).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}))
        self.folder = self.home / "Documents" / "Tideway Studio" / "Onboarding" / "Lina Tan"
        self.folder.mkdir(parents=True)
        self.keys = self.home / "Documents" / "Tideway Studio" / "Credentials"
        self.keys.mkdir(mode=0o700)
        self.source = self.folder / "Employee onboarding.pdf"
        self.original = (SAMPLE / "onboarding.pdf").read_bytes()
        self.source.write_bytes(self.original)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.app = App(self.root, os.environ["BLOODYPDF_CLI"], str(self.source))
        self.wait()
        self.answers = json.loads((SAMPLE / "values.json").read_text(encoding="utf-8"))
        self.assertEqual(set(self.app.fields), set(self.answers), self.app.status.get())

    def wait(self):
        deadline = time.monotonic() + 90
        self.root.update()
        while self.app.busy:
            self.assertLess(time.monotonic(), deadline, self.app.status.get())
            time.sleep(0.02)
            self.root.update()
        self.assertEqual(self.original, self.source.read_bytes())

    def action(self, key, source, **options):
        self.app.tabs[key].invoke()
        self.assertEqual(self.app.active, key)
        self.app.set_source(str(source))
        for name, value in options.items():
            if name in ("output", "password", "owner", "p12"):
                value = str(Path("~") / Path(value).relative_to(self.home))
            self.app.options[name].set(value)
        self.root.update()
        self.app.submit.invoke()
        self.wait()

    @unittest.skipUnless(sys.platform == "darwin", "only the macOS Tk threads crash a forked child")
    def test_mac_starts_the_cli_without_a_fork(self):
        with patch("subprocess._fork_exec", side_effect=OSError("forked beside Tk")):
            self.app.set_source(str(self.source))
            self.wait()
        self.assertEqual(set(self.app.fields), set(self.answers), self.app.status.get())

    def check_saved_name(self, replace):
        import pikepdf
        import pymupdf
        import subprocess

        def form(*args):
            subprocess.run([os.environ["BLOODYPDF_CLI"], "forms", *args],
                           check=True, capture_output=True, timeout=30)

        def name(pdf):
            return next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "full_name")

        blank, source, output, flat = [self.folder / f"{s}.pdf" for s in ("blank", "open", "saved", "flat")]
        values = self.folder / "answers.json"
        with pikepdf.open(self.source) as pdf:
            name(pdf).Ff = 2
            pdf.save(blank)
        for person in ("Alice Young", "Bob Tan"):
            values.write_text(json.dumps({"full_name": person}), encoding="utf-8")
            form("fill", blank, "--values", values, "--out", self.folder / f"{person}.pdf")
        with pikepdf.open(self.folder / "Alice Young.pdf") as pdf:
            if not replace:
                name(pdf).V = "Bob Tan"
            pdf.save(source)
        app = self.app
        app.set_source(str(source))
        self.wait()
        shown = "Alice Young" if replace else "Bob Tan"
        self.assertEqual(app.fields["full_name"].get(), shown)
        app.fields["buddy"].set("Mei Chen")
        app.options["output"].set(str(output))
        if replace:
            source.write_bytes((self.folder / "Bob Tan.pdf").read_bytes())
        original = source.read_bytes()
        files = set(self.folder.iterdir())
        for button in (app.secondary, app.submit):
            app.status.set("")
            button.invoke()
            self.wait()
            self.assertIn("changed" if replace else "appearance", app.status.get().lower())
            reason = "source_changed" if replace else "unsupported PDF, form text appearance does not match its value"
            self.assertEqual(app.result.get("reason"), reason)
            self.assertEqual(set(self.folder.iterdir()), files)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(app.fields["buddy"].get(), "Mei Chen")
        if replace:
            with patch("tkinter.messagebox.askyesno", return_value=True):
                app.tabs["flatten"].invoke()
            app.options["output"].set(str(flat))
            app.submit.invoke()
            self.wait()
            self.assertEqual(app.result.get("reason"), "source_changed")
            self.assertFalse(flat.exists())
            app.set_source(str(source))
            app.tabs["fill"].invoke()
            self.wait()
            self.assertEqual(app.fields["full_name"].get(), "Bob Tan")
            app.fields["buddy"].set("Mei Chen")
            expected = "Bob Tan"
        else:
            expected = "Bob Tan"
            app.fields["full_name"].set("")
            app.fields["full_name"].set(expected)
        app.options["output"].set(str(output))
        app.submit.invoke()
        self.wait()
        self.assertTrue(output.exists(), app.status.get())
        self.assertEqual(source.read_bytes(), original)
        with pikepdf.open(output) as pdf:
            self.assertEqual(str(name(pdf).V), expected)
        form("flatten", output, "--out", flat)
        with pymupdf.open(flat) as doc:
            lines = [line for page in doc for line in page.get_text().splitlines()]
            self.assertIn(expected, lines)
            self.assertIn("Mei Chen", lines)
            self.assertNotIn("Alice Young", lines)
        if not replace:
            # Flatten can be the first operation. Repair only the existing name.
            app.set_source(str(source))
            self.wait()
            app.tabs["flatten"].invoke()
            retry = self.folder / "retry.pdf"
            app.options["output"].set(str(retry))
            app.submit.invoke()
            self.wait()
            self.assertIn("retype", app.status.get().lower())
            self.assertFalse(retry.exists())
            app.tabs["fill"].invoke()
            self.wait()
            app.fields["full_name"].set("")
            app.fields["full_name"].set(expected)
            with patch("tkinter.messagebox.askyesno", return_value=False) as discard:
                app.tabs["flatten"].invoke()
                discard.assert_called_once()
            app.options["output"].set(str(retry))
            app.submit.invoke()
            self.wait()
            self.assertTrue(retry.exists(), app.status.get())
            form("flatten", retry, "--out", self.folder / "verified.pdf")
            with pymupdf.open(self.folder / "verified.pdf") as doc:
                lines = doc[0].get_text().splitlines()
                self.assertIn(expected, lines)
                self.assertNotIn("Alice Young", lines)
            self.assertEqual(source.read_bytes(), original)

    def test_changed_source_requires_reopening(self):
        self.check_saved_name(True)

    def test_stale_name_requires_correction(self):
        self.check_saved_name(False)

    def cli_job(self, action, name):
        from bloodypdf_protection.desktop_job import Job, arguments

        output = self.folder / name
        args = arguments(action, str(self.source), {"output": str(output)})
        job = Job(os.environ["BLOODYPDF_CLI"], args, self.answers if action == "fill" else None)
        return job, output

    def finish_job(self, job):
        job.join(90)
        self.assertFalse(job.is_alive())
        self.assertIsNone(job._cancel_event)
        self.assertEqual(self.original, self.source.read_bytes())
        self.assertFalse(list(self.folder.glob(".bloodypdf-*")))

    @unittest.skipUnless(os.name == "nt", "only Windows cancels through a named event")
    def test_windows_cancel_before_start_saves_nothing(self):
        for action in ("clean", "fill"):
            with self.subTest(action=action):
                job, output = self.cli_job(action, f"{action}.pdf")
                job.cancel()
                job.start()
                self.finish_job(job)
                self.assertEqual(job.code, 130, job.result)
                self.assertFalse(output.exists())
                control, output = self.cli_job(action, f"{action}.pdf")
                control.start()
                self.finish_job(control)
                self.assertEqual(control.code, 0, control.result)
                self.assertTrue(output.is_file())

    @unittest.skipUnless(os.name == "nt", "only Windows cancels through a named event")
    def test_windows_cancel_stops_only_its_own_running_job(self):
        job, output = self.cli_job("clean", "Cancelled.pdf")
        control, kept = self.cli_job("clean", "Kept.pdf")
        control.start()
        job.start()
        while job.process is None and job.is_alive():
            time.sleep(0.001)
        job.cancel()
        job.cancel()
        control.join(90)
        self.finish_job(job)
        self.finish_job(control)
        self.assertEqual(job.code, 130, job.result)
        self.assertFalse(output.exists())
        self.assertEqual(control.code, 0, control.result)
        self.assertTrue(kept.is_file())

    @unittest.skipUnless(os.name == "nt", "only Windows cancels through a named event")
    def test_windows_late_cancel_is_harmless(self):
        job, output = self.cli_job("clean", "Finished.pdf")
        job.start()
        self.finish_job(job)
        saved = output.read_bytes()
        job.cancel()
        self.assertEqual(job.code, 0, job.result)
        self.assertEqual(job.result["outcome"], "saved")
        self.assertEqual(output.read_bytes(), saved)
        # A CLI that never starts must still release the event.
        failed, output = self.cli_job("clean", "Missing.pdf")
        failed.cli = str(self.folder / "missing.exe")
        failed.start()
        self.finish_job(failed)
        failed.cancel()
        self.assertEqual(failed.result, {"reason": "command_failed"})
        self.assertFalse(output.exists())

    def test_fill_blockers_are_shown_before_editing(self):
        import pikepdf

        app = self.app
        for reason in ("unsigned", "XFA", "actions"):
            with self.subTest(reason=reason), pikepdf.open(self.source) as pdf:
                form = pdf.Root.AcroForm
                if reason == "unsigned":
                    form.SigFlags = 3
                elif reason == "XFA":
                    form.XFA = pdf.make_stream(b"<xfa/>")
                else:
                    form.Fields[0].AA = pikepdf.Dictionary(K=pikepdf.Dictionary(S=pikepdf.Name.JavaScript))
                blocked = self.folder / f"Employee onboarding - {reason}.pdf"
                pdf.save(blocked)
                app.set_source(str(blocked))
                self.wait()
                self.assertIn(reason, app.status.get())
                self.assertFalse(app.fields)
                self.assertTrue(app.submit.instate(["disabled"]))
                app.select("clean")
                self.assertFalse(app.submit.instate(["disabled"]))
                app.select("fill")
                self.wait()
                self.assertIn(reason, app.status.get())
                self.assertFalse(app.fields)
        app.set_source(str(self.source))
        self.wait()
        self.assertEqual(set(app.fields), set(self.answers))

    def test_fill_check_and_save_explain_unwritable_answers(self):
        import pikepdf

        app = self.app
        for name, hint in (("full_name", "shorter"), ("buddy", "font")):
            with self.subTest(hint=hint), pikepdf.open(self.source) as pdf:
                field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == name)
                if hint == "shorter":
                    left, bottom, _, top = field.Rect
                    field.Rect = [left, bottom, left + 20, top]
                else:
                    field.DA = "/Missing 12 Tf 0 g"
                source = self.folder / ("Employee onboarding - compact.pdf" if hint == "shorter" else "Employee onboarding - revised.pdf")
                pdf.save(source)
                with patch("tkinter.messagebox.askyesno", return_value=True):
                    app.set_source(str(source))
                self.wait()
                app.import_answers(SAMPLE / "values.json")
                self.assertEqual(app.fields[name].get(), self.answers[name])
                for button in (app.secondary, app.submit):
                    button.invoke()
                    self.wait()
                    self.assertIn(hint, app.status.get())
                    self.assertEqual(app.fields[name].get(), self.answers[name])
                    self.assertFalse(app.result.get("valid"))
                    self.assertFalse(Path(app.options["output"].get()).expanduser().exists())

    def test_scrolling_moves_the_form_and_keeps_every_answer(self):
        app = self.app
        app.import_answers(SAMPLE / "values.json")
        self.root.geometry("1000x480")
        self.root.update()
        self.assertGreater(app.body.winfo_height(), app.scroll.winfo_height())
        down = [("<MouseWheel>", {"delta": -120})]
        if self.root.tk.call("tk", "windowingsystem") == "x11":
            down.append(("<Button-5>", {}))
        if float(self.root.tk.call("info", "tclversion")) >= 9:
            down.append(("<TouchpadScroll>", {"delta": -30 & 0xffff}))
        editors = [record["widget"] for record in app.records.values()]
        self.assertIn("TCombobox", {editor.winfo_class() for editor in editors})
        for sequence, details in down:
            for editor in editors:
                with self.subTest(sequence=sequence, editor=str(editor)):
                    app.scroll.yview_moveto(0)
                    editor.event_generate(sequence, x=5, y=5, **details)
                    self.root.update()
                    self.assertGreater(app.scroll.yview()[0], 0)
                    self.assertEqual({name: value.get() for name, value in app.fields.items()}, self.answers)

    def test_choices_show_labels_and_can_return_to_blank(self):
        import pymupdf

        source = self.folder / "Catering.pdf"
        with pymupdf.open() as document:
            page = document.new_page()
            for index, (name, options) in enumerate({
                    "meal": [("M1", "Vegetarian"), ("M2", "Halal")],
                    "seat": [("A", "Window"), ("B", "Aisle"), ("B", "Middle")]}.items()):
                field = pymupdf.Widget()
                field.field_name, field.field_type = name, pymupdf.PDF_WIDGET_TYPE_COMBOBOX
                field.choice_values, field.rect = options, pymupdf.Rect(72, 72 + 40 * index, 260, 96 + 40 * index)
                page.add_widget(field)
            document.save(source)
        app = self.app
        app.set_source(str(source))
        self.wait()
        meal, seat = (app.records[name]["widget"] for name in ("meal", "seat"))
        self.assertEqual(meal.cget("values"), ("", "Vegetarian", "Halal"))
        # A shared code must not look like a unique option.
        self.assertEqual(seat.cget("values"), ("", "Window", "Shared code [B] · Check PDF"))
        for index, value, label in ((2, "M2", "Halal"), (0, "", ""), (1, "M1", "Vegetarian")):
            meal.current(index)
            meal.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertEqual((app.fields["meal"].get(), meal.get()), (value, label))
        app.fields["meal"].set("M2")
        self.assertEqual(meal.get(), "Halal")
        saved = self.folder / "Catering answers.pdf"
        app.options["output"].set(str(Path("~") / saved.relative_to(self.home)))
        app.submit.invoke()
        self.wait()
        with pymupdf.open(saved) as document:
            self.assertEqual([field.field_value for field in document[0].widgets()][0], "M2")
        app.fields["seat"].set("B")
        app.run("validate")
        self.wait()
        self.assertIn("invalid choice", app.status.get())

    def test_absent_dropdown_is_not_the_empty_export(self):
        import pikepdf

        source = self.folder / "Optional session.pdf"
        with pikepdf.open(self.source) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            field.Opt = pikepdf.Array([["", "Studio tour"], ["H", "Harbour walk"]])
            for key in ("/V", "/I", "/DV", "/AP"):
                if key in field:
                    del field[key]
            pdf.save(source)
        app = self.app
        app.set_source(str(source))
        self.wait()
        record = app.records["orientation"]
        self.assertIsNone(record["value"])
        self.assertEqual(record["widget"].get(), "")
        values = self.folder / "Selection.json"
        values.write_text('{"orientation":""}', encoding="utf-8")
        app.import_answers(values)
        self.assertEqual(record["widget"].get(), "Studio tour")
        saved = self.folder / "Selected.pdf"
        app.options["output"].set(str(saved))
        app.submit.invoke()
        self.wait()
        self.assertTrue(saved.exists(), app.status.get())
        app.set_source(str(saved))
        self.wait()
        record = app.records["orientation"]
        self.assertEqual(record["value"], "")
        self.assertEqual(record["widget"].get(), "Studio tour")

        # An explicit empty export must reach the CLI even if it cannot draw the label.
        for flags, label in [(131072, "Łódź"), (0, "Studio tour")]:
            with self.subTest(flags=flags):
                other = self.folder / f"Optional {flags}.pdf"
                with pikepdf.open(source) as pdf:
                    item = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
                    item.Ff = flags
                    item.Opt = pikepdf.Array([["", label], ["H", "Harbour walk"]])
                    pdf.save(other)
                with patch("tkinter.messagebox.askyesno", return_value=True):
                    app.set_source(str(other))
                self.wait()
                record = app.records["orientation"]
                self.assertEqual(record["widget"].get(), "")
                self.assertFalse(app._submits(record, ""))
                app.import_answers(values)
                self.assertEqual(record["widget"].get(), label)
                self.assertTrue(app._submits(record, ""))
                app.fields["buddy"].set("Mei Chen")
                target = self.folder / f"Result {flags}.pdf"
                app.options["output"].set(str(target))
                app.submit.invoke()
                self.wait()
                if flags:
                    self.assertFalse(target.exists())
                    self.assertRegex(app.status.get().lower(), "font|encoding|unsupported|character")
                else:
                    self.assertTrue(target.exists(), app.status.get())
                    with pikepdf.open(target) as pdf:
                        item = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
                        self.assertEqual(str(item.V), "")

    def test_duplicate_labels_preserve_selected_export(self):
        import pikepdf

        source = self.folder / "Cities.pdf"
        with pikepdf.open(self.source) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            field.Opt = pikepdf.Array([["IL", "Springfield"], ["MO", "Springfield"]])
            field.V = "MO"
            field.I = pikepdf.Array([1])
            pdf.save(source)
        app = self.app
        app.set_source(str(source))
        self.wait()
        choice = app.records["orientation"]["widget"]
        self.assertEqual(choice.current(), 1)
        self.assertIn("MO", choice.get())
        self.assertIn("IL", choice.cget("values")[0])
        choice.current(choice.current())
        choice.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual(app.fields["orientation"].get(), "MO")
        with patch("tkinter.messagebox.askyesno", return_value=False) as discard:
            app.close()
            discard.assert_called_once()
        output = self.folder / "Saved city.pdf"
        app.options["output"].set(str(output))
        app.submit.invoke()
        self.wait()
        self.assertTrue(output.exists(), app.status.get())
        with pikepdf.open(output) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            self.assertEqual(str(field.V), "MO")
            self.assertEqual(list(field.I), [1])

        # A shared export can itself look like the wrong option.
        shared = self.folder / "Shared city code.pdf"
        with pikepdf.open(source) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            field.Opt = pikepdf.Array([["Paris", "Paris"], ["Paris", "Paris, Texas"]])
            field.V = "Paris"
            pdf.save(shared)
        app.set_source(str(shared))
        self.wait()
        self.assertIn("Shared code", app.records["orientation"]["widget"].get())
        self.assertEqual(app.fields["orientation"].get(), "Paris")

    def test_reselect_stale_dropdown(self):
        import pikepdf
        import pymupdf
        import subprocess

        app = self.app
        app.import_answers(SAMPLE / "values.json")
        original = self.folder / "Original answers.pdf"
        app.options["output"].set(str(original))
        app.submit.invoke()
        self.wait()
        source = self.folder / "Updated session.pdf"
        with pikepdf.open(original) as pdf:
            choice = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            choice.V = "Harbour walk"
            choice.I = pikepdf.Array([2])
            pdf.save(source)
        before = source.read_bytes()
        app.set_source(str(source))
        self.wait()
        choice = app.records["orientation"]["widget"]
        self.assertEqual(choice.get(), "Harbour walk")
        choice.current(choice.current())
        choice.event_generate("<<ComboboxSelected>>")
        self.root.update()
        with patch("tkinter.messagebox.askyesno", return_value=False) as discard:
            app.tabs["flatten"].invoke()
            discard.assert_called_once()
        self.assertEqual(app.active, "fill")
        saved = self.folder / "Updated answers.pdf"
        app.options["output"].set(str(saved))
        app.submit.invoke()
        self.wait()
        self.assertTrue(saved.exists(), app.status.get())
        flat = self.folder / "Session.pdf"
        subprocess.run([os.environ["BLOODYPDF_CLI"], "forms", "flatten", saved, "--out", flat],
                       check=True, capture_output=True, timeout=30)
        with pymupdf.open(flat) as doc:
            lines = doc[1].get_text().splitlines()
            self.assertIn("Harbour walk", lines)
            self.assertNotIn("Studio tour", lines)
        self.assertEqual(before, source.read_bytes())

        # A real blank label can also be reselected to replace a stale drawing.
        blank = self.folder / "Blank label.pdf"
        with pikepdf.open(original) as pdf:
            field = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "orientation")
            field.Opt = pikepdf.Array([["", ""], ["S", "Studio tour"]])
            field.V = ""
            field.I = pikepdf.Array([0])
            pdf.save(blank)
        app.set_source(str(blank))
        self.wait()
        widget = app.records["orientation"]["widget"]
        widget.current(0)
        widget.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertTrue(app._submits(app.records["orientation"], ""))

    def test_label_text_refusals_explain_cli_limits_before_start(self):
        app = self.app
        app.select("label")
        target = self.folder / "Labeled.pdf"
        app.options["output"].set(str(target))
        for key in ("header", "footer"):
            for value, hint in (("-- Draft --", "start with --"), ("a" * 1025, "1024")):
                with self.subTest(key=key, hint=hint):
                    app.options[key].set(value)
                    app.submit.invoke()
                    started = app.busy
                    self.wait()
                    self.assertFalse(started)
                    self.assertIn(hint, app.status.get())
                    self.assertFalse(target.exists())
            app.options[key].set("")
        app.options["header"].set("- Draft -")
        app.submit.invoke()
        self.wait()
        self.assertTrue(target.exists(), app.status.get())

    def test_labels_stay_in_place_on_unbalanced_pages(self):
        import pymupdf

        text = b"BT /helv 24 Tf 72 400 Td (Original text) Tj ET\n"
        for name, extra in (("open", b"0.5 0 0 0.5 0 0 cm q"), ("stray", b"Q 0.5 0 0 0.5 0 0 cm"), ("plain", b"")):
            with self.subTest(content=name):
                source, output = self.folder / f"{name}.pdf", self.folder / f"{name} labeled.pdf"
                with pymupdf.open() as document:
                    page = document.new_page(width=612, height=792)
                    page.insert_text((10, 10), " ")
                    document.update_stream(page.get_contents()[0], text + extra)
                    document.save(source)
                self.action("label", source, output=str(output), header="Employee onboarding", numbers=True, start="1")
                with pymupdf.open(output) as document:
                    found = {span["text"]: span for block in document[0].get_text("dict")["blocks"]
                             for line in block["lines"] for span in line["spans"]}
                self.assertEqual(set(found), {"Original text", "Employee onboarding", "1"})
                self.assertAlmostEqual(found["Employee onboarding"]["size"], 10, 2)
                left, top, right, _ = found["Employee onboarding"]["bbox"]
                self.assertAlmostEqual((left + right) / 2, 306, 0)
                self.assertLess(top, 40)

    def test_edits_never_replace_undeclared_objects(self):
        import io
        import re
        import pikepdf
        import pymupdf

        for streams in (False, True):
            with self.subTest(cross_reference_stream=streams):
                source = self.folder / f"Short size {streams}.pdf"
                with pikepdf.new() as pdf:
                    page = pdf.add_blank_page(page_size=(612, 792))
                    font = pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1,
                                              BaseFont=pikepdf.Name.Helvetica)
                    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
                    page.Contents = pdf.make_stream(b"BT /F1 24 Tf 72 400 Td (Original text) Tj ET")
                    data = io.BytesIO()
                    pdf.save(data, object_stream_mode=pikepdf.ObjectStreamMode.generate if streams
                             else pikepdf.ObjectStreamMode.disable, compress_streams=False)
                data = data.getvalue()
                # The table still lists every object. Only the declared size is too low.
                size = int(re.search(rb"/Size (\d+)", data)[1])
                index = b"/Index [ 0 %d ] " % size if streams else b""
                data = re.sub(rb"/Size \d+", index + b"/Size %d" % (size - 2), data)
                source.write_bytes(data)
                output = self.folder / f"Short size {streams} labeled.pdf"
                self.action("label", source, output=str(output), numbers=True, start="1")
                self.assertTrue(output.exists(), self.app.status.get())
                with pymupdf.open(output) as document:
                    self.assertEqual(document[0].get_text().split("\n")[:2], ["Original text", "1"])

    def test_unsupported_required_field_stays_unchanged(self):
        import pikepdf

        source = self.folder / "Notes.pdf"
        with pikepdf.open(self.source) as pdf:
            notes = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "buddy")
            notes.Ff = 4096 | 2
            notes.V = "Existing notes"
            pdf.save(source)
        app = self.app
        app.set_source(str(source))
        self.wait()
        self.assertTrue(app.records["buddy"]["widget"].instate(["disabled"]))
        app.import_answers(SAMPLE / "values.json")
        self.assertEqual(app.fields["buddy"].get(), "Existing notes")
        answers = self.answers.copy()
        del answers["buddy"]
        values = self.folder / "editable.json"
        values.write_text(json.dumps(answers), encoding="utf-8")
        app.import_answers(values)
        target = self.folder / "Updated.pdf"
        app.options["output"].set(str(target))
        app.submit.invoke()
        self.wait()
        self.assertTrue(target.exists(), app.status.get())
        with pikepdf.open(target) as pdf:
            saved = {str(f.T): str(f.get("/V")) for f in pdf.Root.AcroForm.Fields}
            self.assertEqual(saved["buddy"], "Existing notes")
            self.assertEqual(saved["full_name"], answers["full_name"])

    def test_unchanged_required_value_needs_no_rewrite(self):
        import pikepdf

        source = self.folder / "Completed notes.pdf"
        with pikepdf.open(self.source) as pdf:
            buddy = next(f for f in pdf.Root.AcroForm.Fields if str(f.T) == "buddy")
            buddy.Ff = 2
            buddy.V = "Łukasz"
            pdf.save(source)
        app = self.app
        app.set_source(str(source))
        self.wait()
        for name, value in self.answers.items():
            if name != "buddy":
                app.fields[name].set(value)
        target = self.folder / "Preserved.pdf"
        app.options["output"].set(str(target))
        app.submit.invoke()
        self.wait()
        self.assertTrue(target.exists(), app.status.get())
        with pikepdf.open(target) as pdf:
            saved = {str(f.T): str(f.get("/V")) for f in pdf.Root.AcroForm.Fields}
            self.assertEqual(saved["buddy"], "Łukasz")
            self.assertEqual(saved["full_name"], self.answers["full_name"])

    def test_cancel_button_stops_save(self):
        app = self.app
        app.select("clean")
        target = self.folder / "Cancelled copy.pdf"
        app.options["output"].set(str(target))
        app.submit.invoke()
        self.assertEqual(app.secondary.cget("text"), "Cancel")
        self.assertEqual(app.secondary.winfo_manager(), "pack")
        app.secondary.invoke()
        self.wait()
        self.assertIn("Cancelled", app.status.get())
        self.assertFalse(target.exists())

    def test_security_messages_explain_the_next_step(self):
        for reason, hint in (("invalid_password_file", "UTF-8"), ("duplicate_owner_password", "different"),
                             ("unsupported PDF, ambiguous dropdown selection", "distinct"),
                             ("unsupported PDF, conflicting form field restrictions", "corrected form"),
                             ("unsupported PDF, a selected button without a distinct visible mark", "corrected form"),
                             ("unsupported PDF, form text indistinguishable from its background", "corrected form"),
                             ("unsupported PDF, form text may be hidden or clipped", "corrected form"),
                             ("unsupported PDF, conflicting dropdown options", "corrected form"),
                             ("invalid_form", "repaired"), ("provider_timeout", "60 seconds")):
            with self.subTest(reason=reason):
                self.app.result = {"reason": reason}
                self.app._error()
                self.assertIn(hint, self.app.status.get())

    def test_failed_second_save_keeps_first_copy(self):
        app = self.app
        app.import_answers(SAMPLE / "values.json")
        target = self.folder / "Filled.pdf"
        app.options["output"].set(str(target))
        app.submit.invoke()
        self.wait()
        original = target.read_bytes()
        app.submit.invoke()
        self.wait()
        self.assertIn("already exists", app.status.get())
        self.assertEqual(app.secondary.cget("text"), "Use saved copy")
        self.assertEqual(target.read_bytes(), original)
        app.run("validate")
        self.wait()
        self.assertEqual(app.saved, str(target))
        app.fields["buddy"].set("Updated")
        self.assertFalse(app.saved)

    def test_open_close_and_import_protect_unsaved_answers(self):
        app = self.app
        app.import_answers(SAMPLE / "values.json")
        app.fields["buddy"].set("Jia Lim")
        with patch("tkinter.filedialog.askopenfilename", return_value=""), \
                patch("tkinter.messagebox.askyesno") as discard:
            app.choose()
            discard.assert_not_called()
        with patch("tkinter.filedialog.askopenfilename", return_value=str(self.source)), \
                patch.object(self.root, "destroy") as close:
            for action in (app.choose, app.close, lambda: app.import_answers(SAMPLE / "values.json")):
                with patch("tkinter.messagebox.askyesno", return_value=False) as discard:
                    action()
                    discard.assert_called_once()
                    self.assertEqual(discard.call_args.kwargs["default"], "no")
                self.assertEqual(app.fields["buddy"].get(), "Jia Lim")
                close.assert_not_called()
            with patch("tkinter.messagebox.askyesno", return_value=True):
                app.import_answers(SAMPLE / "values.json")
                self.assertEqual(app.fields["buddy"].get(), self.answers["buddy"])
                app.choose()
                self.wait()
                self.assertEqual(app.fields["buddy"].get(), "")
                app.fields["full_name"].set(self.answers["full_name"])
                app.close()
                close.assert_called_once()

    def test_pending_answers_are_never_silently_omitted(self):
        app = self.app
        app.import_answers(SAMPLE / "values.json")
        app.run("validate")
        self.wait()
        self.assertTrue(app.result["valid"])
        app.fields["full_name"].set("Lina Mei Tan")
        self.assertNotIn("valid", app.result)
        self.assertNotIn("passed", app.status.get())
        with patch("tkinter.messagebox.askyesno", return_value=False) as discard:
            app.tabs["sign"].invoke()
            discard.assert_called_once()
        self.assertEqual(app.active, "fill")
        self.assertEqual(app.fields["full_name"].get(), "Lina Mei Tan")
        with patch("tkinter.messagebox.askyesno", return_value=True):
            app.tabs["flatten"].invoke()
        self.assertEqual(app.active, "flatten")
        self.assertFalse(app.fields)

    def test_new_document_resets_labels_permissions_and_credentials(self):
        app = self.app
        app.select("protect")
        defaults = {"header": "", "footer": "", "numbers": True, "start": "1",
                    "password": "", "owner": "", "p12": "", "allow_copy": False,
                    "allow_print": False, "clean_metadata": False, "export": False}
        examples = {"header": "Employee onboarding", "footer": "Private copy", "start": "3",
                    "password": "~/Documents/Tideway Studio/Credentials/Reader.txt",
                    "owner": "~/Documents/Tideway Studio/Credentials/Owner.txt",
                    "p12": "~/Documents/Tideway Studio/Credentials/Studio signing.p12"}
        for name, value in defaults.items():
            app.options[name].set(not value if isinstance(value, bool) else examples[name])
        second = self.folder / "Orientation schedule.pdf"
        second.write_bytes(self.original)
        app.set_source(str(second))
        self.wait()
        self.assertEqual({key: app.options[key].get() for key in defaults}, defaults)
        self.assertNotIn(self.source.stem, app.options["output"].get())

    def test_fill_validate_flatten_and_number(self):
        import pymupdf

        app = self.app
        for field, value in self.answers.items():
            app.fields[field].set(value)
        app.run("validate")
        self.wait()
        self.assertTrue(app.result["valid"], app.status.get())
        filled = self.folder / "Lina Tan - editable.pdf"
        with patch("tkinter.filedialog.asksaveasfilename", return_value=str(filled)):
            app.destination()
        shown = app.options["output"].get()
        self.assertEqual(Path(shown), Path("~") / filled.relative_to(self.home))
        self.assertEqual(Path(shown).expanduser(), filled)
        app.submit.invoke()
        self.wait()
        self.assertTrue(filled.is_file(), app.status.get())
        with pymupdf.open(filled) as document:
            values = {w.field_name: w.field_value for page in document for w in page.widgets()}
            self.assertEqual(self.answers, values)
        before = filled.read_bytes()
        app.tabs["flatten"].invoke()
        self.assertEqual(app.active, "fill")
        self.assertIn("Use saved copy", app.status.get())
        app.secondary.invoke()
        self.wait()
        self.assertEqual(Path(app.source), filled)
        self.assertEqual(before, filled.read_bytes())
        flat = self.folder / "Lina Tan - completed.pdf"
        self.action("flatten", filled, output=str(flat))
        numbered = self.folder / "Lina Tan - staff copy.pdf"
        self.action("label", flat, output=str(numbered), numbers=True, start="1",
                    header="Employee onboarding", footer="Private copy")
        with pymupdf.open(numbered) as document:
            self.assertEqual(len(document), 2)
            for i, page in enumerate(document):
                self.assertFalse(list(page.widgets()))
                for label in ("Employee onboarding", "Private copy", str(1 + i)):
                    self.assertIn(label, page.get_text().splitlines())

    def test_protect_open_and_clean(self):
        import pymupdf

        locked = self.folder / "Lina Tan - protected.pdf"
        passwords = [self.keys / name for name in ("Reader.txt", "Owner.txt")]
        for path in passwords:
            path.write_text(secrets.token_hex(20), encoding="ascii")
        reader, owner = map(str, passwords)
        self.action("protect", self.source, output=str(locked), password=reader, owner=owner)
        with pymupdf.open(locked) as doc:
            self.assertTrue(doc.needs_pass)
            self.assertTrue(doc.authenticate(passwords[0].read_text()))
        self.action("open", locked, password=reader)
        self.assertEqual(self.app.result["page_count"], 2)
        plain = self.folder / "Lina Tan - working copy.pdf"
        self.action("open", locked, password=reader, export=True, output=str(plain))
        self.assertFalse(plain.exists())
        self.action("open", locked, password=owner, export=True, output=str(plain))
        cleaned = self.folder / "Lina Tan - distribution.pdf"
        self.action("clean", plain, output=str(cleaned))
        with pymupdf.open(cleaned) as doc:
            self.assertFalse(doc.needs_pass)
            self.assertFalse(doc.get_xml_metadata())
            self.assertEqual(doc.xref_get_key(-1, "Info")[0], "null")

    def test_sign_and_preserve_signed_copy(self):
        from test_signing import identity, signed_parts

        password = self.keys / "Certificate password.txt"
        bundle = self.keys / "Studio signing.p12"
        signed = self.folder / "Lina Tan - signed.pdf"
        password.write_bytes(secrets.token_hex(20).encode())
        bundle.write_bytes(identity(password.read_bytes())[0])
        self.action("sign", self.source, output=str(signed), password=str(password), p12=str(bundle))
        signature, content = signed_parts(signed.read_bytes())
        self.assertTrue(signature)
        self.assertTrue(content.startswith(self.original))
        target = self.folder / "Lina Tan - revised.pdf"
        self.action("clean", signed, output=str(target))
        self.assertFalse(target.exists())
        self.assertEqual(self.app.result["reason"], "signature_would_be_invalidated")


if __name__ == "__main__":
    unittest.main()
