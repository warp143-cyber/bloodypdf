# Changelog

## v0.4.0

This source release adds [Document Tools](docs/12-document-tools.md) to the desktop and the `forms` and `security` commands to the CLI. [Build with Blood 0.0.30](docs/10-getting-started.md). No installers are included.

- Inspect supported AcroForm fields, validate values, fill a copy and flatten the visible answers. Try the [two-page onboarding example](examples/onboarding/README.md).
- Add headers, footers and numbers to cropped or rotated pages. Label text supports printable ASCII.
- Password-protect a copy, check access or use the owner password to save an unencrypted copy. Remove the document information dictionary and catalog XMP. Sign a separate copy with a local PKCS#12 certificate.
- Install the optional Python provider for the security commands. The companion window also requires Tk. It opens a PDF from disk and saves new files independently of unsaved changes in the main editor.

Document Tools warns about signature restrictions, XFA and field actions before editing. Use `forms inspect INPUT --check-fill` with an input PDF for the same check in the CLI. Validation now checks text fit and font compatibility by building a copy in memory. Flattening keeps revision history. Metadata removal and flattening are unsuitable for redaction. Testing used disposable signing certificates.

This version includes the form merging, page selection and reading order fixes from [v0.3.1](#v031). Page selection also refuses to drop a marked radio button or checkbox when no remaining button of the same field shows that mark. Earlier versions could save a copy with the answer no longer visible, for example when two buttons shared a value.

## v0.3.1

This source release fixes a [form field naming conflict](docs/40-cli-reference.md#form-fields) when combining PDFs. In v0.3.0, a field under an unnamed parent could share its name with a field from another document. Some readers then showed the same answer twice. Rebuild affected copies from the original PDFs and check each answer after reopening the result.

The command also rejects ambiguous dotted field names and stops before saving a renamed field that would be too long to reopen.

Repeating a page now keeps inherited checkbox values in nested fields. Page selection refuses a radio choice that would lose its widget. Combining forms stops if an unsupported widget would discard another form’s editable fields.

The reader keeps Latin references beside Hebrew and Arabic labels in reading order, attaches vowel marks to their letters for text search, and keeps underscore blanks with their labels in position order.

## v0.3.0

This source-only version covers [stages 0 through 3](ROADMAP.md#phase-one). [Build the tools you need](docs/10-getting-started.md#build-from-source) with Blood 0.0.28.

### Try the first release

[Watch the Mac demo](assets/launch/v0.3.0/bloodypdf-v0.3.0.mp4) or [assemble the Rumah Sela handover](docs/11-five-page-upload.md). Three photos, the courtyard plan and the handover notes fit in 1,761,770 bytes. At 1 KB the CLI returned `limit_missed` without writing a file. A [separate benchmark](docs/71-mixed-submission.md) checks six limits using generated images and a statement.

The Windows 11 test used cross-built executables. Building directly on Windows still needs verification. The Linux desktop checks ran on virtual X displays. Reports from physical Wayland sessions would help.

### Prepare and edit PDFs

- Combine JPEG, PNG and selected PDF pages offline. An [optional build](packaging/photocodec/README.md) adds HEIC and WebP photos.
- Set an upload limit and check the measured size. If the document cannot fit, BloodyPDF leaves the originals intact and writes no copy.
- Preview, reorder, duplicate, rotate and crop pages in the desktop app. Undo and redo edits before saving. Windows and Linux previews support zoom from 25 to 400 percent.

### Automate document work

- Rotate and crop pages with `bloodypdf prepare`. Reuse saved settings in `bloodypdf batch` to process folders. Split a PDF at several positions in one command.
- Check the CLI version with `bloodypdf --version`. Embed the [Blood library](docs/50-library-reference.md) to prepare documents in memory.

### Read and search

- Use the separate [PDFium reader](docs/40-cli-reference.md#build-the-reader) to search PDFs and extract text, tables and images. It handles rotated text, right-to-left lines and existing text on searchable scans.
- Extract tables drawn with lines, including two-row tables, and choose top-to-bottom reading order.
- Exclude text and images on hidden layers. Complex shapes on those layers no longer prevent reading a file.
