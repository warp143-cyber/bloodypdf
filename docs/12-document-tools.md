# Complete an onboarding form

Fill in a two-page PDF for Lina Tan’s first day at the fictional Tideway Studio. Keep one editable copy, make a second copy with static answers and print the page number on each page. Then choose whether to protect or sign the result.

[Watch the walkthrough](../assets/launch/v0.4.0/bloodypdf-v0.4.0.mp4) · [Download captions](../assets/launch/v0.4.0/bloodypdf-v0.4.0.srt) · [Check the finished pages](../assets/launch/v0.4.0/completed.png)

If you prefer a terminal, follow the [onboarding commands](../examples/onboarding/README.md). The CLI can fill forms, flatten them and label pages without Python. For the window or any `security` command, install the local provider below.

## Install Document Tools

[Build the CLI](10-getting-started.md#command-line-tool) in the repository root. The [desktop app](10-getting-started.md#desktop-app) is optional. Use a trusted Python 3.11 or later installation with `venv` and `pip`. The window also needs [Tkinter](https://docs.python.org/3/library/tkinter.html) and a graphical session. On Ubuntu, install `python3-venv` and `python3-tk` for the system Python.

For the window, check Tk before creating the virtual environment. Run `python3 -m tkinter` on macOS or Linux, or `py -3.13 -m tkinter` on Windows. Close the test window. If it fails to open, choose a Python installation with Tk support and use that interpreter to create a fresh environment. You can skip the Tk check for CLI security commands.

Run one of these blocks from the repository root. Installation can download dependencies. After setup, document processing works offline. Keep both executable paths in directories writable only by trusted users.

**macOS or Linux**

```sh
python3 -m venv "$HOME/.venvs/bloodypdf"
export BLOODYPDF_PYTHON="$HOME/.venvs/bloodypdf/bin/python"
export BLOODYPDF_CLI="$PWD/bloodypdf"
"$BLOODYPDF_PYTHON" -m pip install ./libs/protection
```

**Windows PowerShell** with Python 3.13 installed

```powershell
py -3.13 -m venv "$HOME\.venvs\bloodypdf"
$env:BLOODYPDF_PYTHON = "$HOME\.venvs\bloodypdf\Scripts\python.exe"
$env:BLOODYPDF_CLI = (Resolve-Path .\bloodypdf.exe).Path
& $env:BLOODYPDF_PYTHON -m pip install .\libs\protection
```

Repeat the two environment variable assignments in a new terminal and reinstall the provider when updating the source.

## Open the window

Start the desktop app from that same terminal so it inherits the settings. Choose **File → Document Tools…** on macOS or Windows. On Linux, choose **Document Tools…** near **Fit** or press Ctrl+Shift+T. The window opens separately. Save any workspace edits first, then choose the saved PDF in the new window.

You can also start Document Tools directly.

```sh
"$BLOODYPDF_PYTHON" -I -m bloodypdf_protection.desktop --cli "$BLOODYPDF_CLI"
```

On Windows PowerShell use this command.

```powershell
& $env:BLOODYPDF_PYTHON -I -m bloodypdf_protection.desktop --cli $env:BLOODYPDF_CLI
```

If the window fails to start, check that both variables contain absolute paths, that the CLI reports `bloodypdf 0.4.0` with `--version` and that the selected Python opens the Tk test window. Install the provider in that same interpreter. Restart the app after changing the settings.

## Complete the sample

Choose a fresh folder for the copies. The walkthrough uses `~/Documents/Tideway Studio/Onboarding/Lina Tan`. The window displays `~` for your home folder. The walkthrough calls its copy of `onboarding.pdf` **Employee onboarding.pdf**. Both contain the same blank form. Remember that **earlier answers can remain recoverable**, even after flattening. Never use these operations to redact information.

1. Select **Fill form**, then **Choose PDF…** and open [onboarding.pdf](../examples/onboarding/onboarding.pdf). Import [values.json](../examples/onboarding/values.json) with **Import answers…**. Check that **Full name** shows Lina Tan, **Buddy** shows Mei Chen and **Orientation** shows Studio tour.
2. Choose **Check answers**. BloodyPDF builds a copy in memory and checks text fit, fonts and saved values for the answers you submit. Check remaining required fields separately. Shorten answers that do not fit.
3. Use **Browse…** to choose `Editable.pdf` and select **Save filled copy**. Open the PDF to check the fit and placement of text. Keep this version if you need to change the answers later.
4. Choose **Use saved copy**, then **Flatten form**. Save as `Completed.pdf` with **Save flattened copy**. In a PDF viewer, check that the answers and the confirmation mark remain visible and the fields are no longer interactive.
5. Choose **Use saved copy** again, then **Page labels**. Enter `Employee onboarding` for the header and `Private copy` for the footer. Enable **Page numbers** and start at 1. Choose `Staff copy.pdf` and **Save labeled copy**.
6. Open `Staff copy.pdf` and inspect both pages. Look for 1 and 2 in the lower right corners. Check that the white background behind each label clears the artwork. The labels appear on the page itself.

If you open another PDF, close the window or import conflicting answers, BloodyPDF asks before discarding unsaved edits. Choose **No** to keep your work.

If the source changes while the form is open, copy your edits elsewhere and reopen the PDF. Check the name and other existing answers before entering your edits again.

For standard Latin fonts, BloodyPDF compares simple text and dropdown drawings with the saved answer or option label. If they disagree, retype the answer or select the option again in **Fill form**, even when the window shows the correct answer. Save and reopen the copy to check it. Importing identical answers leaves the existing drawing in place. Check list boxes, complex drawings and custom fonts visually. If the warning remains, request a repaired copy.

A form can stop saving if its widgets conflict with the field rules or if a simple answer might be hidden or clipped. This check can refuse white text on a transparent background, text smaller than four points or text too close to a field edge, even if it looks clear in your viewer. A required answer cannot contain only spaces. For checkboxes and radio buttons, BloodyPDF can refuse a selection when it cannot distinguish the selected drawing from the unselected one. For example, the check cannot verify a rotated mark or a button with a complex clipping path. It compares drawing instructions, so always check the saved marks on the page. Ask for a corrected form and check the saved copy in a viewer.

If different dropdown labels share a code, the code alone cannot identify the answer. BloodyPDF checks the saved selection index and the visible label before keeping that answer. If either cannot be verified, ask for a corrected form with distinct option codes. Submitting the shared code again cannot resolve the choice. BloodyPDF refuses conflicting option lists. For shared codes it requires one line of dark text with standard font widths that fits inside the drawing. Some valid styles, including complex borders or transformed text, require a corrected form with distinct codes. It refuses adjusted spacing, unverified positioning and drawing over the label, even when the page looks correct.

If a dropdown has a default or a selected index but no current answer or drawing, flattening stops. Some readers display a default that would disappear from the flattened copy. Select the intended answer explicitly, save a filled copy and flatten that copy.

Fields marked **(unchanged)** stay as they are in the saved copy. You can fill other fields even if an unchanged field is required. Before submitting the form, complete any missing required answers in a PDF editor that supports those fields.

If a second save fails, **Use saved copy** still opens the last successful copy until you edit an answer. Choose **Cancel** or press Escape to request cancellation. A running operation may take time to stop. Check the destination before trying again.

When you open a form, BloodyPDF checks for document restrictions before you type. If you see a warning about signatures, ask for an unsigned version without signature fields. For XFA or automatic field actions, ask for a standard AcroForm without those features.

For another form, start with [the supported field types](40-cli-reference.md#forms-and-page-labels). The window uses a temporary file for answers during validation and filling. The original PDF and any JSON you imported remain on disk.

## Choose a final copy

Use `Staff copy.pdf` as the source for each operation. Each write needs a new destination. Keep credential files out of the sample folder.

| Goal | Choose | What to check |
|---|---|---|
| Remove the document author and other document properties | **Remove metadata** | The trailer Info dictionary and catalog XMP are removed. Visible content, annotations, attachments and image metadata can remain. |
| Require a password | **Protect PDF** | Supply separate reader and owner password files, each a UTF-8 text file [without a byte order mark](40-cli-reference.md#document-security). Keep the owner password private. Check the saved copy with **Open protected PDF**. |
| Check access | **Open protected PDF** | With the reader password, check the reported page count. To save an unencrypted copy, use the owner password and select a new destination. |
| Sign the finished document | **Sign PDF** | Supply a password-protected PKCS#12 identity and its password file. The digital signature is invisible and leaves visible signature boxes untouched. Check the resulting signature in the recipient’s verifier. |

Protection and signing produce **separate copies**. Start each from an unsigned, unencrypted PDF. If you want to remove document properties before signing, sign the cleaned copy. Editing after signing can invalidate the signature. See the [credential formats and limits](40-cli-reference.md#document-security) before using your own documents.
