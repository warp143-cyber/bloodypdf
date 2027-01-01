"""BloodyPDF document tools. Run with -I -m bloodypdf_protection.desktop --cli PATH."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import signal
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from .desktop_job import Job, arguments


TOOLS = {
    "fill": ("Fill form", "Save filled copy", "Check the answers before saving. Earlier values remain recoverable."),
    "flatten": ("Flatten form", "Save flattened copy", "Turn current answers into page content and remove the interactive fields."),
    "label": ("Page labels", "Save labeled copy", "Add text and page numbers to every page. Check the margins for overlap."),
    "clean": ("Remove metadata", "Save clean copy", "Remove the document information dictionary and catalog XMP metadata."),
    "protect": ("Protect PDF", "Save protected copy", "Encrypt a copy with AES-256. Choose separate reader and owner password files."),
    "open": ("Open protected PDF", "Check access", "Check the password and page count. Only the owner can save an unencrypted copy."),
    "sign": ("Sign PDF", "Save signed copy", "Add an invisible digital signature to an unsigned, unencrypted document."),
}

INK = "#19293e"
MUTED = "#4f6377"
BLUE = "#1557a0"
PAPER = "#ffffff"
BASE = "#f3f6fa"
BORDER = "#d6dfe9"
NAV = "#172940"
GREEN = "#11694f"
RED = "#ac3039"


def display_path(path):
    """Show files under the current user's home without exposing the account name."""
    try:
        relative = Path(path).relative_to(Path.home())
    except (RuntimeError, ValueError):
        return str(path)
    return str(Path("~") / relative)


def local_path(path):
    """Expand only the current user's home shortcut. Leave other paths unchanged."""
    if path.startswith("~/") or path.startswith("~" + os.sep):
        return str(Path(path).expanduser())
    return path


def display_choices(choices):
    """Tk looks up the selected index by label. Keep each label distinct."""
    counts = Counter(choices.values())
    labels = {code: f"{label} [{code}]" if counts[label] > 1 else label
              for code, label in choices.items()}
    if len(set(labels.values())) != len(labels):
        # A form can contain a literal label identical to a decorated one.
        return {code: f"{i}. {label}" for i, (code, label) in enumerate(labels.items(), 1)}
    return labels


def fill_guidance(reason):
    if "appearance does not match" in reason:
        return "A saved answer differs from its appearance. For shared codes, ask for a corrected form. Otherwise retype or reselect the answer."
    if "without a form" in reason:
        return "No interactive fields found. Choose a fillable PDF."
    if "signed documents" in reason or "signature fields" in reason:
        return "Ask for an unsigned copy without signature fields."
    if "XFA" in reason:
        return "Ask for a standard PDF form without XFA."
    if "field actions" in reason:
        return "Ask for a form without field actions. BloodyPDF cannot run them."
    if "calculations" in reason:
        return "Ask for a form without automatic calculations."
    if "NeedAppearances" in reason:
        return "Ask for a form with field appearances saved in the PDF."
    if "form text space" in reason:
        return "An answer does not fit. Try a shorter answer."
    if "font" in reason and "encoding" not in reason and \
            any(word in reason.lower() for word in ("missing", "not found")):
        return "A form font is missing from this PDF. Ask for a copy that includes its form fonts."
    if "font" in reason or "encoding" in reason:
        return "BloodyPDF cannot write answers in this form's font. Ask for a form with a standard Latin font."
    return None


def text(parent, title, size=14, bold=False, color=INK, **kwargs):
    return tk.Label(parent, text=title, anchor="w", justify="left", bg=parent["bg"],
                    fg=color, bd=0, padx=0, pady=0,
                    font=("TkDefaultFont", -size, "bold" if bold else "normal"), **kwargs)


def style():
    theme = ttk.Style()
    theme.theme_use("clam")
    family = font.nametofont("TkDefaultFont").actual("family")
    theme.configure(".", font=(family, -14), background=PAPER, foreground=INK)
    theme.configure("TButton", font=(family, -14, "bold"), padding=(12, 9), width=0,
                    bordercolor=BORDER, background=PAPER, lightcolor=PAPER, darkcolor=PAPER)
    theme.map("TButton", background=[("active", BASE)], foreground=[("disabled", MUTED)])
    for name, base, hover in (("Save", BLUE, "#0c417d"), ("Nav", NAV, "#213956"),
                              ("Selected", "#285587", "#285587")):
        theme.configure(name + ".TButton", background=base, foreground=PAPER,
                        bordercolor=base, lightcolor=base, darkcolor=base,
                        anchor="center" if name == "Save" else "w", padding=(13, 11))
        theme.map(name + ".TButton", background=[("active", hover)],
                  foreground=[("disabled", "#bccce0"), ("!disabled", PAPER)])
    for name in ("TEntry", "TCombobox"):
        theme.configure(name, padding=(9, 5), fieldbackground=PAPER,
                        bordercolor="#a8b9cc", lightcolor=PAPER, darkcolor=PAPER)
        theme.map(name, fieldbackground=[("disabled", BASE), ("readonly", PAPER)],
                  bordercolor=[("focus", BLUE)])
    theme.configure("TCheckbutton", padding=(0, 6))
    theme.map("TCheckbutton", background=[("active", PAPER)])


class App:
    def __init__(self, root, cli, source=None):
        if not Path(cli).is_absolute():
            raise ValueError("Use an absolute CLI path.")
        self.root = root
        self.cli = str(cli)
        self.busy = False
        self.result = {}
        self.status = tk.StringVar(root)
        self.source = ""
        self.source_digest = None
        self.fields = {}
        self.records = None
        self.fill_blocker = ""
        self.saved = ""
        self.saved_answers = {}
        self.options = {key: tk.StringVar(root) for key in
                        ("header", "footer", "output", "password", "owner", "p12", "start")}
        self.options.update({key: tk.BooleanVar(root) for key in
                             ("numbers", "export", "allow_copy", "allow_print", "clean_metadata")})
        self._reset_document_options()
        root.title("BloodyPDF · Document tools")
        root.minsize(800, 560)
        root.geometry(f"{min(1000, root.winfo_screenwidth())}x{min(710, root.winfo_screenheight() - 80)}")
        root.configure(bg=BASE)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda event: self.cancel())
        root.bind("<Command-o>" if root.tk.call("tk", "windowingsystem") == "aqua"
                  else "<Control-o>", lambda event: self.choose())
        style()
        self._navigation()
        main = tk.Frame(root, bg=BASE)
        main.pack(side="left", fill="both", expand=True)
        self._source_bar(main)
        self._actions(main)
        pane = tk.Frame(main, bg=BASE)
        pane.pack(fill="both", expand=True, padx=(26, 10), pady=(18, 14))
        self.title = text(pane, "", 26, True)
        self.title.pack(fill="x")
        self.help = text(pane, "", 14, color=MUTED)
        self.help.pack(fill="x", pady=(4, 14))
        self.help.bind("<Configure>", lambda event: self.help.configure(wraplength=event.width))
        self.scroll = tk.Canvas(pane, bg=BASE, bd=0, highlightthickness=0)
        bar = ttk.Scrollbar(pane, orient="vertical", command=self.scroll.yview)
        self.scroll.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.scroll.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self.body = tk.Frame(self.scroll, bg=PAPER, padx=20, pady=10,
                             highlightbackground=BORDER, highlightthickness=1)
        item = self.scroll.create_window(0, 0, anchor="nw", window=self.body)
        self.scroll.bind("<Configure>", lambda e: self.scroll.itemconfigure(item, width=e.width))
        self.body.bind("<Configure>", self._bounds)
        # Scrolling must move the form, never change the answer under the pointer.
        for sequence in root.bind_class("TCombobox"):
            if any(name in sequence for name in ("Wheel", "Touchpad", "Button-4", "Button-5")):
                root.unbind_class("TCombobox", sequence)
        if tk.TkVersion >= 9:
            root.bind("<TouchpadScroll>", self._touchpad)
        root.bind("<MouseWheel>", self._wheel)
        root.bind("<Button-4>", self._wheel)
        root.bind("<Button-5>", self._wheel)
        root.bind("<FocusIn>", self._reveal)
        self.options["export"].trace_add("write", lambda *_: self._output_mode())
        self.select("fill")
        if source:
            self.set_source(source)

    def _navigation(self):
        nav = tk.Frame(self.root, bg=NAV, width=212)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        logo = tk.Frame(nav, bg=NAV)
        logo.pack(fill="x", padx=20, pady=(24, 12))
        icon = tk.Canvas(logo, width=28, height=34, bg=NAV, highlightthickness=0)
        icon.pack(side="left", padx=(0, 9))
        icon.create_polygon(1, 1, 18, 1, 27, 10, 27, 33, 1, 33, fill="#e84b50")
        icon.create_polygon(18, 1, 18, 10, 27, 10, fill="#ffc7be")
        for y, end in ((16, 22), (21, 22), (26, 15)):
            icon.create_line(6, y, end, y, fill=PAPER, width=2)
        text(logo, "BloodyPDF", 22, True, PAPER).pack(side="left")
        self.tabs = {}
        for key, (label, _, _) in TOOLS.items():
            if key in ("fill", "protect"):
                title = "DOCUMENT" if key == "fill" else "SECURITY"
                text(nav, title, 11, True, "#a6bdd8").pack(fill="x", padx=24, pady=(20, 8))
            tab = ttk.Button(nav, text=label, command=lambda k=key: self.select(k))
            tab.pack(fill="x", padx=10, pady=2)
            self.tabs[key] = tab
        text(nav, "●   Offline processing", 13, True, "#8fe4c2").pack(side="bottom", pady=20)

    def _source_bar(self, parent):
        header = tk.Frame(parent, bg=PAPER, padx=26, pady=15)
        header.pack(fill="x")
        self.browse = ttk.Button(header, text="Choose PDF…", command=self.choose)
        self.browse.pack(side="right", padx=(18, 0))
        text(header, "SOURCE PDF", 11, True, MUTED).pack(fill="x")
        self.filename = text(header, "No file selected", 16, True)
        self.filename.pack(fill="x", pady=(4, 0))

    def _actions(self, parent):
        footer = tk.Frame(parent, bg=PAPER, padx=26, pady=13)
        footer.pack(side="bottom", fill="x")
        row = tk.Frame(footer, bg=PAPER)
        row.pack(side="bottom", fill="x")
        self.feedback = text(row, "", 14, True, textvariable=self.status)
        self.feedback.bind("<Configure>", lambda e: self.feedback.configure(wraplength=e.width))
        self.submit = ttk.Button(row, command=self.run, style="Save.TButton")
        self.submit.pack(side="right", padx=(10, 0))
        # Pack the message after the buttons so long text wraps instead of clipping them.
        self.feedback.pack(side="left", expand=True, fill="x")
        self.secondary = ttk.Button(row)
        self.dest = tk.Frame(footer, bg=PAPER)
        text(self.dest, "Save as", 14, True).pack(side="left", padx=(0, 12))
        self.change = ttk.Button(self.dest, text="Browse…", command=self.destination)
        self.change.pack(side="right", padx=(10, 0))
        self.target = ttk.Entry(self.dest, textvariable=self.options["output"])
        self.target.pack(fill="x", expand=True)

    def _bounds(self, event):
        self.scroll.configure(scrollregion=(0, 0, event.width, max(event.height, self.scroll.winfo_height())))

    def _wheel(self, event):
        if self.body.winfo_height() > self.scroll.winfo_height():
            delta = -1 if event.num == 4 or event.delta > 0 else 1
            self.scroll.yview_scroll(delta, "units")

    def _touchpad(self, event):
        """Tk 9 packs both distances, in pixels, into one number."""
        height = self.body.winfo_height()
        if height > self.scroll.winfo_height():
            distance = (event.delta + 0x8000 & 0xffff) - 0x8000
            self.scroll.yview_moveto(max(0, self.scroll.yview()[0] - distance / height))

    def _reveal(self, event):
        widget = event.widget
        if not str(widget).startswith(str(self.body) + "."):
            return
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        bottom = top + widget.winfo_height()
        height = self.scroll.winfo_height()
        if top < self.scroll.canvasy(0) or bottom > self.scroll.canvasy(height):
            self.scroll.yview_moveto(max(top - 42, 0) / max(1, self.body.winfo_height()))

    def message(self, value, color=MUTED):
        self.status.set(value)
        self.feedback.configure(fg=color)

    def choose(self):
        if self.busy:
            return
        source = filedialog.askopenfilename(parent=self.root, title="Choose a source PDF",
                                             filetypes=[("PDF documents", "*.pdf")])
        if source:
            self.set_source(source)

    def destination(self):
        current = Path(local_path(self.options["output"].get()))
        path = filedialog.asksaveasfilename(parent=self.root, title="Choose a new file name",
                                           initialdir=str(current.parent), initialfile=current.name,
                                           defaultextension=".pdf", filetypes=[("PDF documents", "*.pdf")])
        if path:
            self.options["output"].set(display_path(path))
            self.target.xview_moveto(1)

    def _reset_document_options(self):
        # Labels and permission choices belong to the previous file only.
        for key in ("header", "footer"):
            self.options[key].set("")
        for key in ("allow_copy", "allow_print", "clean_metadata"):
            self.options[key].set(False)
        self.options["numbers"].set(True)
        self.options["start"].set("1")

    def set_source(self, path):
        if self.busy or not self._confirm_discard("Open this PDF and discard your unsaved answers?"):
            return
        self._reset_document_options()
        self.source = os.path.abspath(path)
        self.source_digest = None
        self.filename.configure(text=Path(self.source).name)
        self.fields.clear()
        self.records = None
        self.fill_blocker = ""
        self.saved = ""
        self.result = {}
        self.select(self.active)

    def _output_mode(self):
        check = self.active == "open" and not self.options["export"].get()
        if check:
            self.dest.pack_forget()
        else:
            self.dest.pack(fill="x", pady=(0, 12))
        caption = "Save unencrypted copy" if self.active == "open" and not check else TOOLS[self.active][1]
        self.submit.configure(text=caption)

    def _answer_state(self):
        return {name: (var.get(), self.records[name].get("rewrite", False))
                for name, var in self.fields.items()}

    def _answers_changed(self, *_):
        if self.saved:
            # Tk also reports writes that leave the value as it was.
            if self.saved_answers == self._answer_state():
                return
            self.saved = ""
            self._controls()
        self.result = {}
        self.message("Answers changed. Check them before saving.")

    def _confirm_discard(self, question, incoming=None):
        if self.saved:
            return True
        for name, field in self.fields.items():
            current = field.get()
            record = self.records[name]
            if not record.get("rewrite") and current == (record["value"] or ""):
                continue
            if incoming is not None and incoming.get(name, current) == current:
                continue
            return messagebox.askyesno("Discard unsaved answers?", question,
                                       parent=self.root, default=messagebox.NO)
        return True

    def _leave_form(self):
        if self.saved:
            self.message("Select Use saved copy to continue with the filled PDF.", BLUE)
            return False
        if not self._confirm_discard("This tool will use the original PDF without your changes. "
                                     "Discard your answers and continue?"):
            return False
        self.fields.clear()
        self.records = None
        return True

    def select(self, key):
        if self.busy:
            return
        if getattr(self, "active", None) == "fill" and self.fields:
            if key == "fill" or not self._leave_form():
                return
        self.active = key
        self.saved = ""
        self._output_mode()
        self.title.configure(text=TOOLS[key][0])
        self.help.configure(text=TOOLS[key][2])
        for name, tab in self.tabs.items():
            tab.configure(style="Selected.TButton" if name == key else "Nav.TButton")
        for name in ("password", "owner", "p12"):
            self.options[name].set("")
        self.options["export"].set(False)
        self.options["output"].set("")
        if self.source:
            source = Path(self.source)
            suffix = {"fill": "filled", "flatten": "flat", "label": "numbered", "clean": "clean",
                      "protect": "protected", "open": "unprotected", "sign": "signed"}[key]
            self.options["output"].set(display_path(source.with_name(f"{source.stem}-{suffix}.pdf")))
            self.target.xview_moveto(1)
        self._render()
        self.message("Original stays unchanged." if self.source else "Choose a PDF to begin.")
        if key == "fill" and self.fill_blocker:
            self.message(self.fill_blocker, RED)
        elif key == "fill" and self.source and self.records is None:
            self.run("inspect")

    def _render(self):
        for widget in self.body.winfo_children():
            widget.destroy()
        self.scroll.yview_moveto(0)
        key = self.active
        if key == "fill":
            self._form()
        elif key in ("flatten", "clean"):
            if key == "flatten":
                self.note("Before flattening", "Save your answers in the source first. Notes and links stay interactive.")
                self.note("Check every page", "Earlier answers can still be recovered. Never use flattening for redaction.")
            else:
                self.note("What stays in the copy", "Visible text, notes, attachments and embedded image metadata can remain. Never use this tool for redaction.")
                self.note("Use an unsigned PDF", "Editing a signed document would invalidate the signature.")
        elif key == "label":
            self.entry("Header", "header")
            self.entry("Footer", "footer")
            self.check("Page numbers", "numbers")
            self.entry("Start at", "start")
            self.note("Layout", "Headers and footers are centered. Page numbers sit at the lower right. Use printable ASCII text.")
        elif key == "protect":
            self.entry("Reader password file", "password", browse=True)
            self.entry("Owner password file", "owner", browse=True)
            self.check("Allow printing", "allow_print")
            self.check("Allow copying", "allow_copy")
            self.check("Remove document information and catalog XMP", "clean_metadata")
            self.note("File access", "Use different passwords in two private UTF-8 files. Permission flags depend on the viewer.")
        elif key == "open":
            self.entry("Password file", "password", browse=True)
            self.check("Save an unencrypted copy with the owner password", "export")
            self.note("Check access", "The access check reports the number of pages. Open the document in a PDF viewer to read it.")
        elif key == "sign":
            self.entry("PKCS#12 certificate", "p12", browse=True)
            self.entry("Certificate password file", "password", browse=True)
            self.note("Finish all edits first", "Use a password-protected certificate bundle and a private UTF-8 password file. Verify the signed copy independently.")
        self._controls()

    def note(self, heading, detail):
        text(self.body, heading, 15, True).pack(fill="x", pady=(8, 4))
        info = text(self.body, detail, 14, color=MUTED)
        info.pack(fill="x", pady=(0, 14))
        info.bind("<Configure>", lambda e: info.configure(wraplength=e.width))

    def check(self, title, name):
        ttk.Checkbutton(self.body, text=title, variable=self.options[name]).pack(anchor="w")

    def entry(self, title, name, browse=False):
        text(self.body, title, 13, True).pack(fill="x", pady=(0, 4))
        row = tk.Frame(self.body, bg=PAPER)
        row.pack(fill="x", pady=(0, 12))
        box = ttk.Entry(row, textvariable=self.options[name], state="readonly" if browse else "normal")
        box.pack(side="left", fill="x", expand=True)

        def pick():
            path = filedialog.askopenfilename(parent=self.root, title=title)
            if path:
                self.options[name].set(display_path(path))
                box.xview_moveto(1)

        if browse:
            ttk.Button(row, text="Choose…", command=pick).pack(side="right", padx=(10, 0))

    def _form(self):
        if self.fill_blocker:
            self.note("This PDF cannot be filled", "Choose another PDF or select a different tool.")
            return
        if self.records is None:
            self.note("Choose a fillable PDF", "BloodyPDF will list its fields here. You can type your answers or import a JSON file.")
            return
        if not self.records:
            self.note("No interactive fields", "Try another form or choose a different tool.")
            return
        bar = tk.Frame(self.body, bg=PAPER)
        bar.pack(fill="x", pady=(0, 5))
        ttk.Button(bar, text="Import answers…", command=self._import).pack(side="right")
        count = len(self.records)
        text(bar, f"{count} field" + ("" if count == 1 else "s") + "    ·    * Required", 14, True).pack(side="left")
        grid = tk.Frame(self.body, bg=PAPER)
        grid.pack(fill="x")
        grid.columnconfigure((0, 1), weight=1, uniform="field")
        for index, (name, field) in enumerate(self.records.items()):
            cell = tk.Frame(grid, bg=PAPER)
            cell.grid(row=index // 2, column=index % 2, sticky="ew",
                      padx=(0, 10) if index % 2 == 0 else (10, 0), pady=(1, 6))
            caption = name.replace("_", " ")
            caption = caption[:1].upper() + caption[1:]
            if field["required"]:
                caption += " *"
            if field.get("unsupported"):
                caption += "  (unchanged)"
            elif field["read_only"]:
                caption += "  (read only)"
            text(cell, caption, 13, True).pack(fill="x", pady=(0, 4))
            value = self.fields[name]
            if field["choices"] and not field["read_only"]:
                editor = ttk.Combobox(cell, values=list(field["display"].values()),
                                      textvariable=field["label"], state="readonly")
                editor.bind("<<ComboboxSelected>>", lambda event, field=field, value=value:
                            value.set(list(field["choices"])[event.widget.current()]))
            else:
                editor = ttk.Entry(cell, textvariable=field["label"] if field["read_only"] else value,
                                   state="disabled" if field["read_only"] else "normal")
            editor.pack(fill="x")
            field["widget"] = editor

    def _inspect(self):
        self.records = {}
        self.fields.clear()
        reason = self.result.get("fill_blocker")
        if reason:
            self.fill_blocker = fill_guidance(reason) or reason
            self._render()
            self.message(self.fill_blocker, RED)
            return
        for item in self.result["fields"]:
            name = item["name"]
            field = self.records.setdefault(name, dict(item, choices={}))
            if item["kind"] not in ("text", "radio", "checkbox", "combo", "list"):
                field["read_only"] = True
            if item["kind"] in ("checkbox", "radio"):
                field["choices"].setdefault("Off", "Off")
            elif item["choices"] and not item["value"] and all(option["value"] for option in item["choices"]):
                field["choices"].setdefault("", "")
            for option in item["choices"]:
                value, label = option["value"], option["label"]
                if value == "" and field["kind"] in ("combo", "list"):
                    field["empty_export"] = True
                known = field["choices"].setdefault(value, label)
                if known != label:
                    field["choices"][value] = f"Shared code [{value}] · Check PDF"
                    field.setdefault("shared", set()).add(value)
        for name in self.result.get("unsupported_fields") or ():
            if name in self.records:
                self.records[name].update(read_only=True, unsupported=True)
        for name, field in self.records.items():
            field["display"] = display_choices(field["choices"])
            self.fields[name] = tk.StringVar(self.root, value=field["value"] or "")
            self.fields[name].trace_add("write", self._answers_changed)
            field["label"] = tk.StringVar(self.root)
            self.fields[name].trace_add("write", lambda *_, name=name: self._show_label(name, edited=True))
            self._show_label(name)
        self._render()
        self.message("Review the fields and enter your answers." if self.records else "No fields found.")

    def _show_label(self, name, edited=False):
        field = self.records[name]
        value = self.fields[name].get()
        label = field["choices"].get(value, value)
        # Exclude a synthetic placeholder but allow a real option with a blank label.
        redrawable = field["kind"] == "text" or (
            field["kind"] == "combo" and value in field["choices"]
            and (value != "" or field.get("empty_export", False))
            and value not in field.get("shared", ())
        )
        if edited:
            # Retyping or reselecting can refresh a stale drawing even if the value stays the same.
            selects_empty = value == "" and field["value"] is None and field.get("empty_export", False)
            field["rewrite"] = selects_empty or bool(redrawable) and all(
                32 <= ord(c) <= 126 or 160 <= ord(c) <= 255 and ord(c) != 173 for c in label
            )
        # Missing /V is not a selection of an option whose export value is "".
        unselected = not edited and field["value"] is None
        field["label"].set("" if unselected else field["display"].get(value, value))

    def _import(self):
        path = filedialog.askopenfilename(parent=self.root, title="Import answers",
                                          filetypes=[("JSON objects", "*.json")])
        if path:
            self.import_answers(path)

    def import_answers(self, path):
        def unique(pairs):
            data = dict(pairs)
            if len(data) != len(pairs):
                raise ValueError
            return data

        try:
            path = Path(path)
            if path.is_symlink() or not path.is_file():
                raise ValueError
            with path.open("rb") as stream:
                raw = stream.read(1048577)
            if len(raw) > 1048576:
                raise ValueError
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            if not isinstance(data, dict) or not data:
                raise ValueError
            for name, value in data.items():
                if name not in self.fields or not isinstance(value, str):
                    raise ValueError
                field = self.records[name]
                if field["read_only"] and not (field.get("unsupported") and value == self.fields[name].get()):
                    raise ValueError
                value.encode("utf-8")
        except (ValueError, OSError, RecursionError):
            self.message("Choose a UTF-8 JSON object with editable field names and text values.", RED)
            return
        if not self._confirm_discard("Replace unsaved answers with the imported values?", data):
            return
        for name, value in data.items():
            field = self.records[name]
            selects_empty = (field.get("empty_export") and field["value"] is None
                             and value == "" and not field["read_only"])
            if self.fields[name].get() != value or selects_empty:
                self.fields[name].set(value)
        self.message(f"Imported {len(data)} answers. Check before saving.")

    def _controls(self):
        state = "disabled" if self.busy else "normal"
        for button in [*self.tabs.values(), self.browse, self.change, self.target]:
            button.configure(state=state)
        ready = self.source and (self.active != "fill" or self.records)
        self.submit.configure(state=state if ready else "disabled")
        self.secondary.pack_forget()
        if self.busy:
            self.secondary.configure(text="Cancel", command=self.cancel)
        elif self.saved:
            self.secondary.configure(text="Use saved copy", command=lambda: self.set_source(self.saved))
        elif self.active == "fill" and self.records:
            self.secondary.configure(text="Check answers", command=lambda: self.run("validate"))
        else:
            return
        self.secondary.pack(side="right", before=self.feedback)

    @staticmethod
    def _submits(field, value):
        """Send changed answers, and blank required fields so the CLI reports them."""
        if field["read_only"]:
            return False
        if field.get("rewrite") or value != (field["value"] or ""):
            return True
        blank = not value or value == "Off" and field["kind"] in ("checkbox", "radio")
        return field["required"] and blank and value not in field.get("shared", ())

    def run(self, action=None):
        if self.busy:
            return
        action = action or self.active
        options = {name: var.get() for name, var in self.options.items()}
        self.result = {}
        self._controls()
        try:
            for key in ("output", "password", "owner", "p12"):
                options[key] = local_path(options[key])
            args = arguments(action, self.source, options)
            values = None
            if action in ("fill", "validate"):
                values = {name: var.get() for name, var in self.fields.items()
                          if self._submits(self.records[name], var.get())}
                if not values:
                    raise ValueError("Enter an answer to continue.")
        except ValueError as error:
            self.message(str(error), RED)
            return
        self.busy = True
        self.locked = []
        self._lock(self.body)
        self._controls()
        self.message("Reading fields…" if action == "inspect" else "Working locally…", BLUE)
        self.job = Job(self.cli, args, values, self.source_digest if action != "inspect" else None)
        self.job.start()
        self.root.after(40, self._finish)

    def _lock(self, parent):
        for child in parent.winfo_children():
            if isinstance(child, ttk.Widget) and "disabled" not in child.state():
                child.state(["disabled"])
                self.locked.append(child)
            self._lock(child)

    def cancel(self):
        if self.busy:
            self.job.cancel()
            self.message("Waiting for cancellation…")

    def close(self):
        if self.busy:
            self.message("Wait for the current task to finish before closing.")
        elif self._confirm_discard("Close Document Tools and discard your unsaved answers?"):
            self.root.destroy()

    def _finish(self):
        if self.job.is_alive():
            self.root.after(40, self._finish)
            return
        self.busy = False
        for widget in self.locked:
            widget.state(["!disabled"])
        self.locked.clear()
        self.result = self.job.result
        code = self.job.code
        action = self.job.args[1]
        if action == "inspect":
            self.source_digest = self.job.source_digest
        self.job = None
        self._controls()
        if code in (130, -signal.SIGINT):
            self.message("Cancelled. Check the destination before retrying.")
        elif code:
            self._error()
        elif action == "inspect":
            self._inspect()
        elif action == "validate" and self.result.get("valid") is True:
            self.message("Submitted answers passed the checks.", GREEN)
        elif self.result.get("outcome") == "opened":
            count = self.result["page_count"]
            self.message(f"Access confirmed for {count} page" + ("" if count == 1 else "s") + ".", GREEN)
        elif self.result.get("outcome") == "saved":
            self.saved = self.result["output"]
            self.saved_answers = self._answer_state()
            label = "Saved unencrypted copy" if action == "open" else "Saved"
            if action == "fill" and any(field.get("unsupported") for field in self.records.values()):
                label += " · Unsupported fields unchanged"
            self.message(f"{label} · {Path(self.saved).name}", GREEN)
            self._controls()
        else:
            self.message("Unexpected response. Check the destination.", RED)

    def _error(self):
        if self.result.get("errors"):
            issue = self.result["errors"][0]
            name = issue["name"]
            if name in self.fields:
                self.records[name]["widget"].focus_set()
            self.message(f"{name} · " + issue["code"].replace("_", " "), RED)
            return
        messages = {
            "invalid_input": "Check the PDF and the selected files.",
            "source_changed": "The source PDF changed or moved after its fields were read. Nothing was saved. Reopen the PDF and check your answers.",
            "encrypted_input": "This PDF is encrypted. Use Open protected PDF to save an unencrypted copy with the owner password, then choose that copy.",
            "invalid_form": "The PDF form is damaged. Ask for a repaired copy and try again.",
            "invalid_password_file": "Choose a readable UTF-8 password file with one nonempty line and no byte order mark. PDF passwords may be up to 127 bytes.",
            "duplicate_owner_password": "Choose different passwords for the reader and owner.",
            "provider_timeout": "The security operation took longer than 60 seconds. No copy saved. Try a smaller PDF.",
            "invalid_certificate": "Check the certificate and its password file.",
            "invalid_password": "The password did not unlock this PDF.",
            "owner_password_required": "Use the owner password to save an unencrypted copy.",
            "signature_would_be_invalidated": "This would invalidate a signature. Use an unsigned PDF.",
            "provider_unavailable": "Check the installation of the Python security provider.",
            "command_failed": "Could not run BloodyPDF. Check the CLI and destination.",
        }
        reason = self.result.get("reason", "command_failed")
        if "conflicting form field restrictions" in reason:
            self.message("The form gives conflicting rules for a field. Ask for a corrected form.", RED)
            return
        if "without a distinct visible mark" in reason:
            self.message("A selected button may look unchecked. Ask for a corrected form.", RED)
            return
        if "hidden or clipped" in reason or "indistinguishable from its background" in reason:
            self.message("An answer may not be visible in the copy. Ask for a corrected form.", RED)
            return
        if "conflicting dropdown options" in reason:
            self.message("The PDF gives conflicting choices for a dropdown. Ask for a corrected form.", RED)
            return
        if "ambiguous dropdown selection" in reason:
            self.message("A dropdown uses one code for different options. Ask for a form with distinct option codes.", RED)
            return
        if "appearance does not match" in reason:
            self.message(fill_guidance(reason), RED)
            return
        if self.active == "fill":
            guidance = fill_guidance(reason)
            if guidance:
                self.message(guidance, RED)
                return
        self.message(messages.get(reason, reason.replace("_", " ").capitalize() + "."), RED)


def main():
    parser = argparse.ArgumentParser(description="BloodyPDF document tools")
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if not args.cli.is_absolute() or not args.cli.is_file():
        parser.error("Supply the absolute path of the BloodyPDF executable.")
    if args.input and not args.input.is_absolute():
        parser.error("Supply an absolute input path.")
    root = tk.Tk()
    App(root, args.cli, args.input)
    root.mainloop()


if __name__ == "__main__":
    main()
