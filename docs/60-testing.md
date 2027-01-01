# Testing BloodyPDF

Use these test plans to validate development and future builds. Each result applies to the revision and target tested. To contribute a case now, link its [feature ID](20-features.md), specify synthetic input, list steps and give an observable result.

## PDF comparison and desktop tests

Install Pillow, PyMuPDF and `pypdfium2==5.15.2` in the test environment. The comparison tests use two engines to check page geometry, orientation and text. On Ubuntu 26.04 x64, install a C compiler, `pkg-config`, the [desktop development packages](10-getting-started.md), `xvfb`, `xauth`, `libxtst6`, `dbus-daemon` and `metacity`. The GTK tests copy the library from pypdfium2 into an isolated directory. Set `BLOODYPDF_LINUX_PDFIUM` to an absolute path to test a specific `libpdfium.so`.

```sh
cd tests/integration
python3 -B -m unittest -v test_linux_pdfium test_linux_page_edits test_linux_zoom
```

The file chooser test runs Metacity on a separate X display with an 800 × 450 logical work area and enlarged text. It checks Add, Save, Cancel and keyboard input. Use the [Xfwm4 instructions](../tests/fixtures/linux_chooser.c) for the additional screen sizes.

## Rumah Sela upload

The [handover example](11-five-page-upload.md) combines three JPEGs with two report pages. From the repository root, after fetching dependencies and installing the Python packages above, run these commands on macOS or Linux.

```sh
out=$(mktemp -d)
mkdir "$out/cli"
blood build cli.main --release --offline -o "$out/cli/bloodypdf"
BLOODYPDF_OUT="$out" python3 -B -m unittest discover -s tests/integration -p test_rumah_sela.py -v
```

The two tests check photo order and orientation, report text and rendering, the saved size, unchanged originals and the refusal to write a copy at 1 KB. They use temporary copies of the four files.

## Forms and document protection

[Install Document Tools](12-document-tools.md#install-document-tools) and set `BLOODYPDF_CLI` and `BLOODYPDF_PYTHON` to absolute executable paths. Install PyMuPDF in that Python environment for independent rendering and password checks. Put OpenSSL 3 on `PATH` for the independent signature check. Use disposable credentials only. The last command needs a graphical session and Tk.

From the repository root on macOS or Linux, run the following commands. On Windows PowerShell, replace `"$BLOODYPDF_PYTHON"` with `& $env:BLOODYPDF_PYTHON`.

```sh
"$BLOODYPDF_PYTHON" -B -m unittest discover -s tests/reading -p 'test_form*.py' -v
"$BLOODYPDF_PYTHON" -B -m unittest discover -s tests/reading -p 'test_font_encoding.py' -v
"$BLOODYPDF_PYTHON" -B -m unittest discover -s tests/reading -p 'test_flatten*.py' -v
"$BLOODYPDF_PYTHON" -B tests/integration/test_protection.py -v
"$BLOODYPDF_PYTHON" -B tests/integration/test_signing.py -v
"$BLOODYPDF_PYTHON" -B tests/integration/test_document_tools.py -v
```

- For F-5007 through F-5010 and F-5014, check each answer in the [onboarding sample](../examples/onboarding/README.md). Repeat on rotated and cropped pages. Use an unavailable choice in a separate values file and confirm exit 3 with no partial copy.
- For F-5014, compare validation with filling for a text answer wider than its field and for conflicting font mappings. Both commands must refuse the same input and leave no output. Open a form with field actions and confirm Document Tools warns before accepting answers.
- For F-7001, F-7002 and F-7004, check access with both passwords and a wrong password. Confirm that only the owner can export an unencrypted copy. Check document properties and catalog XMP both with and without metadata removal.
- For F-7005, verify the detached signature against the signed bytes with OpenSSL. Change a byte in the test payload and check that verification fails. A disposable certificate tests integrity without establishing public trust.
- For the [Document Tools window](12-document-tools.md#open-the-window), also start from the native desktop app on each target. Run the sample, cancel a file selection, try an occupied destination and check that the original and any existing copy remain unchanged. The Python window test does not exercise the native launcher.

## Size limit example

| Requirement | Test | Expected result |
|---|---|---|
| REQ-3001-01 — Accept decimal KB and MB | TEST-3001-01 — Compare 2 MB and 2,000 KB | Both limits equal 2,000,000 bytes. |
| REQ-3001-02 — Check actual bytes against an inclusive limit | TEST-3001-02 — Check 1,999,999, 2,000,000 and 2,000,001 bytes | Only the last value exceeds the limit. |
| REQ-3001-03 — Report unreachable limits | TEST-3001-03 — Use a limit smaller than the smallest allowed output | Report the miss and measured size. Never report success. |

## Document checks

- Disconnect networking. Compare source checksums before and after success, cancellation and failure. Keep originals intact.
- Reopen the copy in two independent viewers. Check page count, IDs, order, crop and orientation against the preview. Undo a change and check that the earlier layout returns.
- Check extracted text and inspect vector lines at high zoom. Read the smallest reference code at the same zoom before and after compression.
- Test an invalid input and an already-small file. Confirm that the same choices in the library, CLI and desktop produce equivalent pages and warnings.
- For future redaction work, check hidden content, previous revisions, search and extraction independently. Covering content visually is insufficient.

Report the revision, environment, expected and observed outcomes, failures and skipped cases. Follow the [benchmark procedure](70-benchmarks.md) for timing claims.

## Platform checks

Run Windows acceptance checks on Windows 11 x64.

Use Ubuntu 26.04 LTS for Linux acceptance tests. Test the CLI and desktop bundle on x64 and the CLI and library on ARM64. Checks on other Ubuntu releases are optional.

For each [planned download](../ROADMAP.md#planned-downloads), record the revision, OS build, CPU and required instruction set, artifact checksum, installed components and their versions. Keep separate results for build, launch, document processing and installation. A cross-build alone leaves runtime checks open.

1. Build on the target system. Install the packaged CLI on a clean machine without a compiler, desktop app or developer libraries. Run the stage 1 job from a script with networking disabled. Check the exit status, parse the JSON and compare reported bytes with the file on disk. Test the library separately from a minimal Blood application.
2. Run from a different working directory. Use spaces and non-ASCII characters in paths. Test an existing output, a source alias, a read-only destination, cancellation and a missing file. On Windows include a locked destination. Reject unsafe writes, preserve originals and remove temporary output.
3. For each desktop bundle, launch from the OS, open multiple files, preview, cancel Save As, then export and reopen. Test the system file picker or its documented alternative. Cover both Wayland and X11 if claiming both on Linux. Verify the packaged CLI works from a terminal.
4. Install an earlier build, upgrade and remove it. For a first release, use a previous test build. Verify publisher and package integrity, check that required libraries load outside the build tree, and confirm user documents survive removal. Repeat with optional components absent.
5. Compare page IDs, geometry, extracted text, warnings, size decisions and readable detail across systems. Record actual bytes separately on each. Require identical bytes only for the documented deterministic configuration with fixed resources and metadata.

Report a failed, skipped or unavailable target explicitly. A working CLI cannot establish desktop support. Verify each language package in its advertised runtime separately.
