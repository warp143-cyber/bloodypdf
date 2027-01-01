# Command-line interface reference

F-9003 covers a standalone program that calls the [Blood library](50-library-reference.md). This guide covers [building and running the v0.4.0 CLI](10-getting-started.md#build-from-source). Syntax, fields and exit codes may still change.

See [Forms and page labels](#forms-and-page-labels) to complete an existing form and [Document security](#document-security) to protect or sign a copy. See [Read and inspect PDFs](#read-and-inspect-pdfs) for `inspect`, `chapters`, `annotations` and the separate `bloodypdf-read` commands.

## Stage 1 example

A developer could run this single command from a terminal, a build job or an application that can start a process. Pass filenames as separate arguments when calling from code.

```text
bloodypdf prepare "photo A.jpg" --pages 2 statement.pdf B.png --pages 5 statement.pdf C.jpg --target 2MB --output "upload copy.pdf" --json
```

Here each page selection applies only to the next PDF. Inputs keep their order. The program adjusts eligible new photos within the quality bounds, leaves imported text and vector pages intact and measures the finished bytes. It must work offline. Without a target, page assembly should also work on its own.

| Option | Meaning |
|---|---|
| `--pages LIST` | Use one-based page numbers. `2,1,2` repeats page 2 and `2-5` includes both endpoints. See [page lists](#page-lists). |
| `--page-rotate N` | Turn every page from the next input clockwise by `90`, `180` or `270` degrees, added to any rotation it already has. |
| `--page-crop X,Y,WIDTH,HEIGHT` | Show only this rectangle of every page from the next input, in whole points from the top left of the displayed page after `--page-rotate`. On a page whose size is not a whole number of points, such as A4, the edge can differ by less than one point. |
| `--target SIZE` | Use decimal units B, KB or MB. A limit of `2MB` allows 2,000,000 bytes. |
| `--quality-floor N` | Set the minimum JPEG retry quality from 1 to 100. The default is 55. |
| `--max-edge PX` | Limit the longer side of a photo in pixels without enlarging it. |
| `--streams MODE` | Use `keep` or `compress` for uncompressed page data. The default is `keep`. See [Stream compression](#stream-compression). |

`bloodypdf --version` prints the program name and version.

### Page lists

A list joins these forms with commas and no spaces. It keeps your order and every repeat.

| Form | Pages |
|---|---|
| `4` | Page 4 |
| `2-5` | Pages 2 through 5 |
| `3-` | Page 3 through the last page |
| `end` or `z` | The last page, also in a range such as `3-end` |

A list that cannot be read, such as `3-1`, `-3`, `last` or `odd`, gives reason `invalid_page_selection`. A list that names an absent page gives `page_missing`.

### Turn and crop pages

`--pages`, `--page-rotate` and `--page-crop` can come in any order before their input, each at most once. Use `--pages` only for PDFs. Both rotation and cropping work for photos. A photo with its own page settings takes a sheet alone. This example turns page 2 and then keeps an area of 400 by 300 points.

```text
bloodypdf prepare --pages 2 --page-rotate 90 --page-crop 50,60,400,300 report.pdf --output part.pdf --json
```

A crop outside the visible page gives reason `invalid_crop`. A crop only hides content. The rest stays in the file, and the result warns `cropped pages keep their hidden content`.

## What `prepare` keeps from PDFs

**Keep the original PDFs.** A prepared copy can lose unsupported features. Digital signatures will not remain valid. See the [library reference](50-library-reference.md) for details.

Each PDF argument is a separate input, even when the same path appears twice. To keep links between two pages, select them together in one `--pages` argument.

### Page labels and bookmarks

Supported page labels follow their pages when you select, reorder or repeat them. If any input contributes labels, pages without one show their position in the new file.

Supported bookmarks are kept when their target page is selected. If `--pages` repeats a page within one input, its bookmarks open the first copy. When a parent bookmark is dropped, its remaining children move up a level. Bookmarks open in page fit mode.

### Form fields

Supported fields stay editable. When a parent has no name, its first named descendants count as top-level fields. When top-level field names repeat, the first keeps its name and later ones are numbered, so a second `Code` becomes `Code (2)` unless that name is already taken. In that case the command uses the next free number. Each renamed field has its own value, and filling one does not fill the other. Scripts or import tools that use the old name may need updating.

The command keeps supported standard fonts, simple embedded Type 1C and TrueType fonts, and alignment from each input. Widgets for the same field on a repeated page stay linked to each other. Editing the copy leaves the original page unchanged. Check the fonts, values and behavior before relying on the result. The command stops with exit code 3 if leaving out a page would drop a marked button while other buttons of that field stay and none of them shows the same mark. This covers radio buttons and checkboxes, and uses the state of the buttons even if the field stores another value. A remaining button that is hidden, sits on a layer or has no separate drawings for on and off does not replace a visible mark. Marks on screen and on paper count separately. Button positions and drawings are not compared, so check the result if a form uses blank or unusual ones. Each copy of a repeated page counts on its own. A file that still lists a marked button from a page removed earlier by another tool can be refused too. A selected or default value must also still belong to a remaining button. The command also stops if an unsupported widget would discard editable fields. If the inputs have more than one unnamed root field, the command refuses the merge with exit code 3, even when the children have different names. It also refuses a dotted field name that overlaps another root name, or a generated name that would exceed the 65,536-byte limit after UTF-16 encoding.

### Attachments

Document-level attachments are copied only when one input includes every page of its PDF. Order does not matter, and a repeated page does not replace a missing one. For a two-page `report.pdf`, the first command copies its attachments and the second omits them because each input is incomplete.

```text
bloodypdf prepare --pages 2,1 report.pdf --output whole.pdf --json
bloodypdf prepare --pages 1 report.pdf --pages 2 report.pdf --output halves.pdf --json
```

When attachment filenames repeat, later ones get a number before the extension, such as `report (2).pdf`. Including a complete PDF twice therefore copies its attachments twice.

The output can hold up to 1,024 of these attachments and about 64 MiB of attachment data. Files beyond either limit, external files and unsupported encodings are left out with a warning. File dates and portfolio settings are not kept.

Omitting document-level attachments does not redact a PDF. Selected pages can still contain attached files, hidden content or personal data.

### Loss warnings

These warnings can accompany a `saved` result. `N` stands for a count. Some report a possible loss based on what the input contains, so check the affected feature in the output.

| Warning | What to check |
|---|---|
| `document metadata is omitted` | Properties such as title and author, and catalog XMP metadata, are not copied. |
| `some document attachments are omitted` | An input was incomplete, or an attachment or its settings could not be kept. |
| `digital signatures will not remain valid` | Use the original when a valid signature matters. |
| `accessibility structure may be lost` | Tags used by assistive technology may be missing. |
| `named destinations may be lost` | Links that use a named location may not work. |
| `bookmarks open in page fit mode and unsupported bookmarks or settings may be lost` | Compare the bookmarks with the original. |
| `some page labels could not be copied` | At least one input has unsupported labels. |
| `some form settings may be incomplete` | Test the form, including its fonts and any automatic behavior. |
| `removed links with unavailable local destinations (N)` | Links to pages that are not available in the output were removed. |
| `duplicate fields were renamed (N)` | Update anything that refers to the old field names. |
| `duplicate attachments were renamed (N)` | Look for numbered attachment names. |

Layers have their own warnings, described under [Layer visibility](#layer-visibility).

## Stream compression

A PDF stores page drawing instructions and images in blocks called streams. `--streams` controls whether `prepare` compresses the ones that are still uncompressed.

```text
bloodypdf prepare report.pdf --streams compress --output smaller.pdf --json
```

| Mode | Effect |
|---|---|
| `keep` | Leaves stream encodings as they are. This is the default. |
| `compress` | Applies lossless Flate compression to uncompressed page contents and images when that makes them smaller. |

This compression preserves the decoded data, including every image sample. Streams that already have a filter, such as JPEG images, are left alone. So are other kinds of streams, including fonts and attachments. A file with nothing suitable to compress may not get smaller.

Both modes store matching images and supported fonts once when that makes the file smaller. Only exact matches in stored data and settings are shared. Copies with separate supporting objects, such as font descriptors, can remain separate.

### Photo settings and targets

`--streams` does not change photo quality or pixel count. Those follow `--preset`, `--quality-floor`, `--max-edge` and the other [photo controls](#pixels-and-quality). `--streams compress` does not turn off lossy photo retries. Add `--preset lossless` to prevent them.

```text
bloodypdf prepare photo.jpg report.pdf --streams compress --preset lossless --target 2MB --output upload.pdf --json
```

`--target` applies to the finished file, after sharing and any stream compression. Each photo quality attempt is measured the same way. If no attempt fits, the command reports `limit_missed` and saves nothing. A target does not turn on stream compression.

### Stream limits

`compress` skips a stream above 64 MiB and compresses at most 256 MiB of uncompressed stream data per attempt. Very complex files can reach an internal work limit sooner. Streams beyond these limits stay uncompressed, without a warning.

In either mode, `prepare` skips resource sharing if the comparison exceeds its work limit or the assembled file has more than 1,000,000 cross-reference entries, including the reserved entry for object zero. Other input and output limits still apply.

Use `--streams` at most once. Missing, repeated or unknown values give exit code 3. `split` does not accept this option.

## Pipes and binary output

`prepare` can read one input from standard input and write the finished PDF to standard output. Use `-` for either one. Other commands do not accept `-` this way.

```sh
cat report.pdf | bloodypdf prepare - --output new.pdf
bloodypdf prepare cover.jpg --pages 2-5 - --output - < report.pdf > new.pdf
```

The first command saves a normal file. The second places a photo before pages 2 through 5 of the piped PDF and writes the result as raw bytes. `--output -` also works when every input is a file.

On Windows, use `cmd` redirection. Some PowerShell versions change binary data in pipes and redirects. From PowerShell, pass the whole command to `cmd`.

```text
cmd /c "bloodypdf prepare - --output - < report.pdf > new.pdf"
```

### Input rules

- Use `-` as an input at most once, including after `--pages LIST`. A second one gives exit code 3 with reason `invalid_arguments`.
- Errors about standard input use `-` as the path. The CLI identifies the format from the bytes, just as it does for a file without an extension.
- Standard input is held in memory and counts toward the 512 MiB limit for all inputs together.
- To use a file that is really named `-`, write `./-`.

### Messages and JSON

| Output | Without `--json` | With `--json` |
|---|---|---|
| `--output new.pdf` | `Saved` message on standard output, warnings and errors on standard error | One JSON object on standard output |
| `--output -` | PDF on standard output, warnings and errors on standard error, no success message | PDF on standard output, one JSON object and a newline on standard error |

With `--output -`, usage errors also send their JSON to standard error. Keep the streams separate. Merging them with `2>&1` can corrupt the PDF. This command keeps the PDF and the result apart.

```sh
bloodypdf prepare - --target 2MB --output - --json < report.pdf > new.pdf 2> result.json
```

On success, `path` is `-`. The size here is an example.

```json
{"outcome":"saved","path":"-","page_count":5,"actual_bytes":1843200,"limit_bytes":2000000,"warnings":[]}
```

### Before you redirect

**Redirect to a new filename.** The shell usually empties an existing file before `bloodypdf` starts, so the command cannot protect it. Never redirect output over an input. Use `--output new.pdf` when you want the command to refuse an existing destination.

- The command refuses to write to an input file when it can identify the same file behind standard output. If a report would append to a known input, the command exits with code 4 without writing the report. These checks cannot undo truncation by the shell.
- The command refuses to write a PDF to a terminal. Redirect or pipe standard output.
- Rejected input and a missed size limit write no PDF bytes. The shell can still leave an empty file behind.
- The whole PDF is built before the first byte is written. There is no progressive output.
- If a write fails partway, bytes already sent cannot be taken back. Check the exit code of `bloodypdf` itself, and discard the output unless it is 0. Many shells report only the last command in a pipeline by default.
- If the report pipe closes after the PDF has been saved or sent, `prepare` exits with code 4. A completed file remains on disk. Interrupting a pipe can leave a partial stream. If the reporting pipe is also full, you may get exit code 130 without a cancellation message.

## Split a PDF

To put pages 1 and 2 of the five-page statement in `parts/part-1.pdf` and pages 3 through 5 in `parts/part-2.pdf`, run this command. Choose an output directory that does not yet exist.

```text
bloodypdf split statement.pdf --before 3 --output-dir parts --json
```

Use an increasing list such as `--before 2,4` to write `part-1.pdf`, `part-2.pdf` and `part-3.pdf`. Up to 1,023 positions are allowed. All parts are saved together or not at all.

On success, `path` names the new directory. The page count and `actual_bytes` cover all parts together.

### Split at bookmarks

**Keep the original PDF.** Check each part before using it. Digital signatures will no longer be valid.

```text
bloodypdf split FILE --bookmarks --output-dir NEW_DIR [--json]
```

`NEW_DIR` must not exist yet. The two split options can appear in either order after the file, and `--json` must come last. This example writes one PDF for each top-level bookmark range.

```text
bloodypdf split report.pdf --bookmarks --output-dir chapters --json
```

Files are named `part-1.pdf`, `part-2.pdf` and so on in page order. Bookmark titles never become filenames. Pages before the first bookmark become a part titled `Front matter`. Run [`chapters`](#chapters) first to preview the ranges.

```json
{"outcome":"saved","output":"chapters","parts":[{"file":"part-1.pdf","title":"Introduction","first":1,"last":3},{"file":"part-2.pdf","title":"Results","first":4,"last":12}],"warnings":["bookmarks open in page fit mode and unsupported bookmarks or settings may be lost","annotations may be lost or incomplete","removed links with unavailable local destinations (2)"]}
```

This result uses `output` for the directory, where `--before` uses `path`. In each part, `first` and `last` are one-based source pages with both ends included. Without `--json`, warnings go to standard error.

Both split modes keep supported bookmarks to pages in each part, including nested bookmarks. They open in page fit mode. Page labels continue the original numbering. A link to a page within the part still goes there. The command reports how many links it removes because the destination is unavailable.

Parts can retain text fields and annotations. Check the fonts and values before relying on a form. A split that would invalidate the selected option or appearance of a button group is refused. Unsupported bookmarks, named destinations and accessibility information can be lost. Document properties such as the Info title and author, catalog XMP metadata and document-level attachments are omitted. A page can still contain personal data, hidden content or attached files. Splitting does not redact a PDF.

The input can be up to 512 MiB. A bookmark split can create up to 1,024 parts totaling 512 MiB. To limit repeated processing, it refuses a file when the declared object count multiplied by the number of parts exceeds 67,108,864. The `--bookmarks` option requires top-level bookmarks that point directly to pages. Missing bookmarks or unsupported top-level destinations give exit code 3.

### Layer visibility

Both `prepare` and `split` preserve the initial visibility and lock settings of supported PDF layers. The controls appear in a flat list. Alternate configurations and radio groups are omitted with a warning. When `prepare` merges inputs, layers with the same name stay separate. Each keeps its own visibility and lock, and later ones get suffixes such as `Notes (2)` with a warning.

The commands refuse ambiguous settings, including duplicate names within one input and automatic visibility rules. The current limit is 1,024 layers per source and per result. Check the output in a viewer that supports layers. Turning a layer off leaves the underlying content in the file.

## Prepare a batch

`batch` makes a separate PDF from each input file. Source files stay unchanged. The output directory must not exist yet.

```sh
bloodypdf batch cover.jpg scans --recursive --jobs 2 --target 2MB --output-dir ready > report.jsonl
```

| Option | Meaning |
|---|---|
| `--output-dir NEW` | Required. Names the new directory for the PDFs. |
| `--recursive` | Includes subfolders of each input folder. |
| `--jobs N` | Runs 1 to 8 files at a time. The default is 1. |
| `--format NAME` | Writes the report as `jsonl`, `json` or `csv`. The default is `jsonl`. |
| `--json` | Short for `--format json`. Do not combine it with `--format`. |

The `prepare` quality, edge, stream, target and photo flags also work and apply to each file separately. Use each flag at most once. `batch` does not accept standard input, `--pages`, `--page-rotate`, `--page-crop` or `--output`.

### Files and order

Arguments keep their order, and each folder expands in place. Entries sort by the UTF-8 bytes of their exact names, so `10.pdf` comes before `2.pdf`. With `--recursive`, a subfolder's files appear at its position in that order.

Folders contribute PDF, JPEG, PNG, WebP, HEIC and HEIF files by extension in any letter case, including hidden files. Other files and symbolic links are skipped. A file you name directly always gets a report row, even if it is missing or unsupported.

Outputs are numbered by position, starting with `000001.pdf`. A failed file leaves a gap. If the second of three files is damaged, you get `000001.pdf` and `000003.pdf`.

### Read the report

Reports go to standard output in input order. JSONL has one object per line, and `json` returns one array.

```json
{"index":1,"input":"cover.jpg","output":"ready/000001.pdf","result":{"outcome":"saved","path":"ready/000001.pdf","page_count":1,"actual_bytes":1843200,"limit_bytes":2000000,"warnings":[]}}
```

`output` is the planned path, even when no file was saved. `result` is the usual `prepare` result. Look for an `outcome` other than `saved`. A limit miss reports the smallest attempted size. Input and output errors include a `reason`. A missing file gives `file_missing`, and a symbolic link you named gives `symlink_input`.

CSV has the columns `index,input,output,outcome,page_count,actual_bytes,limit_bytes,reason,warnings`. Absent values are empty and `warnings` holds a JSON array. Paths that a spreadsheet could read as formulas start with an added apostrophe. Use JSON when you need exact paths.

### Batch limits and exit status

Existing `prepare` limits apply to each file. Each group holds at most `--jobs` inputs. An input over 64 MiB runs alone. The CLI also stops adding inputs to a group when the converted images and documents reach 64 MiB. Decoded images and results need additional memory. Start with one job for large files.

Before creating the output directory, the command refuses the whole batch with exit code 3 if it finds any of these problems.

- No supported files
- More than 10,000 jobs or 50,000 folder entries
- Folders nested more than 32 levels deep
- An unreadable folder or a name that is not UTF-8

Errors found before processing write one JSON object to standard error and nothing to standard output. If that diagnostic would modify a known input, the CLI exits with code 4 in silence. Use new paths for both redirects. After processing starts, a failed file does not stop the others. The exit status is the highest [code](#results-and-exit-codes) from any file, so a nonzero status can still leave usable PDFs. Check each row.

On interruption, completed files remain in the output directory. The command exits with code 130 and tries to close an open JSON array and report the interruption on standard error. A write in progress may be incomplete. Use JSON Lines to recover complete rows and check the directory for any file saved just before cancellation.

## Reuse settings

`settings save` stores `prepare` options in a new local JSON file.

```sh
bloodypdf settings save upload.json --streams compress --target 2MB --quality-floor 70 --json
bloodypdf prepare photo.jpg --settings upload.json --grayscale --output upload.pdf --json
bloodypdf batch scans --settings upload.json --output-dir ready > report.jsonl
```

The first command writes this file.

```json
{"version":1,"options":["--streams","compress","--target","2MB","--quality-floor","70"]}
```

With `--json`, a successful save returns `outcome`, `path` and `actual_bytes`. Otherwise it prints `Saved settings upload.json`.

Save at least one of `--streams`, `--target`, `--max-edge`, `--quality-floor` or the [photo and layout flags](#photo-and-layout-controls). Input and output paths, page selections, report flags, `--jobs`, `--recursive` and `--settings` cannot be stored.

Settings load only when you pass `--settings FILE`, at most once per command. The saved options act as if typed at that position. You can add other flags, but a flag that is also in the file counts as repeated and is refused. It does not override the saved value. Options missing from the file keep their usual defaults. In `batch`, put `--settings` before any `--` separator. Names after it stay literal.

A settings file can hold up to 65,536 bytes and 64 option tokens, counting flags and values separately. Unknown fields and other versions are refused.

| Problem | Exit | Reason |
|---|---|---|
| The save destination exists | 4 | `already_exists` |
| The settings file cannot be written | 4 | `write_failed` |
| A flag is invalid or repeated, including `--settings` | 3 | `invalid_arguments` |
| The loaded file is missing, damaged, unsupported, too large or a symbolic link | 3 | `invalid_settings` |

If settings cannot be loaded, no PDF or output directory is created.

## Results and exit codes

These results apply to `prepare`. See [form and security results](#form-and-security-results) for the document commands.

| Exit | JSON outcome | What the caller can do |
|---|---|---|
| 0 | `saved` | Read the path, page count, actual bytes, requested limit and warnings. |
| 2 | `limit_missed` | Inspect the best attempted size and limit. Ask before lowering quality or increasing the limit. |
| 3 | `invalid_input` | Read the reason and any affected input. Correct the arguments or page numbers, or use a supported file. |
| 4 | `output_error` | Choose another destination or resolve a write failure. |
| 130 | `output_error` with reason `cancelled` | The command was interrupted. Run it again if you still need the copy. |

Only success publishes a new copy. A miss never leaves an oversized file at the requested destination. With `--json`, the command writes one result to standard output. Human diagnostics go to standard error. With `prepare --output -`, the PDF uses standard output and the JSON goes to standard error. See [Pipes and binary output](#pipes-and-binary-output) for failed writes and redirects. A script should check the exit status and handle unknown failures without parsing translated messages.

## Photo and layout controls

The default build accepts JPEG and PNG photos. A build with extra decoders also accepts still HEIC and WebP files. BloodyPDF applies orientation, including JPEG and PNG EXIF orientation, before manual rotation or cropping. It preserves fractional dimensions and adds blank space if a page side would measure less than one point. Animated WebP files are refused. Missing decoders and damaged photos return `decode_failed`.

Each photo can have up to 40 million pixels. The combined inputs must fit within 512 MiB both before and after converting HEIC and WebP photos to lossless PNG. Exceeding either limit returns `input_too_large`. An opaque converted photo can be compressed to meet a target. Choose `--preset lossless` to prevent a lossy retry.

These optional flags work with `prepare` and apply to every photo in the command. Imported PDF pages keep their own size and content. Use each flag at most once. Repeated flags and malformed values are refused.

### Sheet and placement

| Flag | Values | Effect |
|---|---|---|
| `--paper` | `A4`, `A3`, `Letter` or `WIDTHxHEIGHTmm` | Sets the sheet size. Custom sides are above 0 and up to 5080 mm. |
| `--orientation` | `auto`, `portrait`, `landscape`, `declared` | Turns the sheet. `declared` keeps the width and height as listed or typed. |
| `--margin-mm` | 0 to 2540 | Sets the same margin on all four sides, in millimeters. |
| `--align` | `center`, `top-left`, `top`, `top-right`, `left`, `right`, `bottom-left`, `bottom`, `bottom-right` | Positions the photo inside the margins. |
| `--fit` | `fit`, `fill`, `original`, `stretch` | Sizes the photo inside the margins. |
| `--per-sheet` | `1` or `2` | Places one or two photos on each sheet. |

A4 is 210×297 mm, A3 is 297×420 mm and Letter is 612×792 points. One inch is 25.4 mm or 72 points. Millimeter values accept up to two decimal places.

Any flag in this table turns on sheet layout, starting from A4 with `auto` orientation. Without one, each photo gets its own page with no margin. If the longer side exceeds 14,400 points, the page scales down proportionally to that limit.

- `fit` shows the whole photo and keeps its proportions.
- `fill` covers the area inside the margins, keeps proportions and crops the overflow.
- `original` uses the photo's original size.
- `stretch` matches both sides of the area and can distort the photo.

This example centers a photo on a 120×120 mm sheet. The 10 mm margins leave a 100×100 mm area. A 200×100 mm photo is placed at 100×50 mm, 10 mm from the left and 35 mm from the top. With `--fit fill` it covers the full area instead and loses 50 mm on each side.

```text
bloodypdf prepare photo.jpg --paper 120x120mm --margin-mm 10 --align center --fit fit --output sheet.pdf --json
```

### Two photos per sheet

`--per-sheet 2` pairs neighboring photos in input order, with the first on the left. It never pairs photos across a PDF. A photo without a partner stays in the left slot.

```text
bloodypdf prepare A.jpg C.jpg --paper A4 --orientation landscape --margin-mm 10 --per-sheet 2 --output pair.pdf --json
```

### Pixels and quality

| Flag | Values | Effect |
|---|---|---|
| `--source-dpi` | 1 to 9600, default 72 | Sets the photo's original size as pixels divided by DPI, in inches. |
| `--dpi` | 1 to 9600 | Limits the pixels kept for each placed inch. Never adds pixels. |
| `--rotate` | `0`, `90`, `180`, `270` | Turns the photo clockwise, in degrees. |
| `--crop` | `x,y,width,height` | Keeps a rectangle measured in whole pixels from the top left, which is `0,0`. |
| `--grayscale` | No value | Removes color. |
| `--preset` | `lossless` or `lossy` | Chooses how photo data may be compressed. |

DPI values are whole numbers. Crop width and height must be at least 1. Crop coordinates refer to the photo after `--rotate`, and the rectangle must lie inside every photo in the command.

`--rotate` and `--crop` do not change imported PDF pages. The result warns when a PDF is among the inputs. Use [`--page-rotate` or `--page-crop`](#turn-and-crop-pages) for those pages.

At 72 DPI, a 600×600 pixel photo has an original size of about 211.67×211.67 mm. With `--source-dpi 300` it is 50.8×50.8 mm.

This example places a square photo on a sheet of 2×2 inches, or 144×144 points. At 150 DPI, a 600×600 pixel photo is reduced to 300×300 pixels. A 120×120 pixel photo stays at 120×120 pixels.

```text
bloodypdf prepare photo.jpg --paper 50.8x50.8mm --margin-mm 0 --fit fit --dpi 150 --output small.pdf --json
```

If `--max-edge` is also set, the stronger reduction applies once to both sides. Pixel counts are rounded to the nearest whole pixel, with ties rounded up.

This example turns a 600×600 pixel photo clockwise and keeps the left half of the result.

```text
bloodypdf prepare photo.jpg --rotate 90 --crop 0,0,300,600 --output cropped.pdf --json
```

`--preset lossless` never tries a lossy quality, even to meet `--target`. If the result is too large, the command reports `limit_missed`. Color and pixel count can still change when requested with flags such as `--grayscale`, `--dpi` or `--crop`.

`--preset lossy` can discard detail. It starts at quality 85, or at `--quality-floor` when that is higher. It may then try 70 and 55 to meet a target, but never goes below the floor. PNG transparency is preserved.

```text
bloodypdf prepare photo.jpg --preset lossy --quality-floor 70 --grayscale --target 2MB --output gray.pdf --json
```

Without `--preset`, a result above `--target` can trigger an automatic retry for JPEG photos and opaque converted photos. The command tries quality 85, 70 and 55, skipping values below `--quality-floor`. The highest quality that fits is saved. A floor above 85 prevents this retry.

### Warnings

`prepare` returns `Detail may be lost` once when `--preset lossy` is set and the output includes at least one photo. It appears with or without a target, whatever the final quality. Imported PDFs can also produce [loss warnings](#loss-warnings) and layer warnings, even without photos.

An automatic retry can also discard detail, and it adds no warning. Use `--preset lossless` when that is unacceptable.

With `--json`, warnings appear in the `warnings` array of the `saved` result. The array is empty when there are none. The example above could return this result, with a size that depends on the photo.

```json
{"outcome":"saved","path":"gray.pdf","page_count":1,"actual_bytes":1843200,"limit_bytes":2000000,"warnings":["Detail may be lost"]}
```

Without `--json`, each warning is a line on standard error and the `Saved` message goes to standard output. With `--output -` there is no `Saved` message. The exit code is 0 in both modes. Results other than `saved` carry no warnings.

### Original JPEG data

With a sheet layout flag or `--preset lossless`, a grayscale or three-channel JPEG is copied into the PDF unchanged when only its placement changes. The copy includes embedded metadata, which can contain camera details and location. Orientation still displays correctly.

A crop that keeps the whole upright image and `--grayscale` on a single-channel JPEG also allow reuse. A partial crop, a manual quarter turn, color conversion, downsampling or recompression rebuilds the photo from pixels.

## Forms and page labels

Use the [fictional onboarding form](../examples/onboarding/README.md) to try these commands. They use local files. Write each copy to an unused path with `--out`. Keep the arguments in the order shown and put `--json` last for machine-readable results.

```text
bloodypdf forms inspect INPUT [--check-fill] [--json]
bloodypdf forms validate INPUT --values FILE [--json]
bloodypdf forms fill INPUT --values FILE --out NEW.pdf [--json]
bloodypdf forms flatten INPUT --out NEW.pdf [--json]
bloodypdf forms label INPUT [--header TEXT] [--footer TEXT] [--numbers [--start N]] --out NEW.pdf [--json]
```

### Inspect and validate

`forms inspect` (F-5014) returns one entry per field widget in page and annotation order. A widget is the control on a page. The same field can have several widgets. A document without widgets returns `{"fields":[]}`. **The report includes current answers.** Keep it private when working with personal data.

Use `forms inspect INPUT --check-fill --json` before collecting answers. If a document-wide restriction prevents filling, the report includes a `fill_blocker` string alongside `fields`. When a widget type or flag prevents editing, the optional `unsupported_fields` array lists the affected field names. Omit them from the answers to leave those fields unchanged. Inspection still succeeds. An empty field list means there are no widgets to fill. Check specific answers with `forms validate`.

Each entry has a one-based `page`, fully qualified `name`, field `kind`, current `value`, rectangle `bounds`, available `choices`, `read_only` and `required` flags, and `max_length`. Absent values and length limits appear as `null`. The PDF input limit is 512 MiB. Inspection accepts up to 4,096 widgets and 4,096 choices per field.

Supply a UTF-8 JSON object of field names and string answers. Use a regular file of at most 1 MiB with 1 to 4,096 distinct names, each up to 4,096 bytes. Symbolic links, duplicate keys, numbers, booleans and nested values are refused. This example changes three answers in the sample.

```json
{"full_name":"Lina Tan","orientation":"Studio tour","confirmed":"Yes"}
```

| Field | Accepted answer |
|---|---|
| Single-line text | Printable ASCII or U+00A0 through U+00FF except U+00AD. Use an empty string to clear an optional field. |
| Combo box or single-select list | Use the choice’s `value`, which can differ from its displayed `label`. A value shared by options with different labels is refused. |
| Checkbox or radio group | Use an export value from `choices`. Use `Off` to clear an optional selection when the group allows it. |

`forms validate` checks the supplied answers, builds the proposed PDF in memory and reopens it to verify the values. It writes no file. Success yields `{"valid":true,"errors":[]}`. Missing answers for other required fields can still leave the form incomplete. A field rule failure exits with 3 and lists at most one problem per submitted field, in input order, without repeating the answer. For example, a choice outside the sample orientation list gives this result.

```json
{"valid":false,"errors":[{"name":"orientation","code":"invalid_choice"}]}
```

Other field errors are `unknown_field`, `ambiguous_field`, `read_only`, `unsupported_field`, `required`, `too_long` and `unsupported_text`. If the PDF cannot be filled, validation exits with 3 and reports `outcome` set to `invalid_input`, a `reason` and the input `path`. This includes unsupported fonts, text that does not fit and document restrictions. Saving also requires a writable, unused destination.

### Fill, flatten and label

For simple text and dropdowns with supported Latin fonts, filling or flattening can stop when an existing drawing disagrees with the saved answer. For a dropdown the comparison uses the visible option label. To refresh the drawing, include the affected field explicitly in the JSON for `forms fill`. Send the export value shown by `forms inspect` for the correct option. Review the saved copy before flattening. List boxes, unusual font encodings and complex drawings still need a visual check.

A form can stop saving if its widgets conflict with the field rules or if a simple answer might be hidden or clipped. This check can refuse white text on a transparent background, text smaller than four points or text too close to a field edge, even if it looks clear in your viewer. A required answer cannot contain only spaces. For checkboxes and radio buttons, BloodyPDF can refuse a selection when it cannot distinguish the selected drawing from the unselected one. For example, the check cannot verify a rotated mark or a button with a complex clipping path. It compares drawing instructions, so always check the saved marks on the page. Ask for a corrected form and check the saved copy in a viewer.

If different dropdown labels share a code, the code alone cannot identify the answer. BloodyPDF checks the saved selection index and the visible label before keeping that answer. If either cannot be verified, ask for a corrected form with distinct option codes. Submitting the shared code again cannot resolve the choice. BloodyPDF refuses conflicting option lists. For shared codes it requires one line of dark text with standard font widths that fits inside the drawing. Some valid styles, including complex borders or transformed text, require a corrected form with distinct codes. It refuses adjusted spacing, unverified positioning and drawing over the label, even when the page looks correct.

If a dropdown has a default or a selected index but no current answer or drawing, flattening stops. Some readers display a default that would disappear from the flattened copy. Select the intended answer explicitly, save a filled copy and flatten that copy.

**These operations append revisions. Earlier answers can remain recoverable.** Never use them for redaction. Start with an unsigned PDF. Reopen every saved copy and check its appearance before sending it.

- `forms fill` (F-5009) validates all supplied answers before saving an editable copy. Other answers remain unchanged. Every field needs a name, so neither this command nor `forms flatten` accepts a form with an unnamed parent field, including one that `prepare` merged. Names can have up to 4,096 bytes. Text needs a supported Helvetica, Times or Courier font with WinAnsi encoding or a compatible encoding dictionary. Each character used in the appearance must map to the expected glyph. The command refuses multiline, password, comb, rich-text, file-selection and multi-select fields. XFA, calculations, missing button appearances and requests to regenerate appearances can also prevent filling.
- `forms flatten` (F-5010) draws the stored field appearances onto the pages and removes interactive fields from the current revision. Check that the appearances match the answers first. Signed forms, XFA, calculations, field actions, requests to regenerate appearances, hidden widgets and missing appearances for filled fields can prevent flattening. Notes and links remain annotations and can overlap the new page content.
- `forms label` (F-5007, F-5008) centers a header or footer and places page numbers at the lower right of each visible page after rotation and cropping. Supply at least one option. `--numbers` starts at 1 unless you set `--start` to a number from 1 through 999999. Each text label must contain visible text and fit in 10-point Helvetica, with at most 1,024 printable ASCII characters. The command rejects a footer that collides with the number. Each label has a white background that can cover existing content. Check the saved pages for overlaps. The viewer’s page navigation labels stay unchanged.

Before adding labels or drawing flattened answers, the CLI reads the existing page content so that clipping and scaling do not hide the new text. It refuses to save if it encounters incomplete page instructions, an unsupported page content filter such as LZW, or more than 1 GiB of decoded page content. Inline images need a supported uncompressed layout with a known size. Compressed inline images and instructions split across streams can prevent saving even when a viewer opens the PDF. Keep the editable original and check the saved pages in a viewer.

## Document security

[Install the provider](12-document-tools.md#install-document-tools) and set `BLOODYPDF_PYTHON` to its absolute Python executable path. Security commands accept regular local files and refuse symbolic links. Use a new path for each copy. A PDF input or result can be up to 256 MiB. The provider has a 60-second timeout.

```text
bloodypdf security protect INPUT --password-file FILE --owner-password-file FILE [--allow-print] [--allow-copy] [--clean-metadata] --out NEW.pdf [--json]
bloodypdf security open INPUT --password-file FILE [--out NEW.pdf] [--json]
bloodypdf security clean INPUT --out NEW.pdf [--json]
bloodypdf security sign INPUT --p12 FILE --password-file FILE --out NEW.pdf [--json]
```

Supply each password in its own restricted file, up to 4,096 bytes. Write one nonempty UTF-8 line without a byte order mark. One final LF or CRLF is optional. PDF passwords are limited to 127 UTF-8 bytes. Keep passwords, keys and certificate bundles outside the project and separate from documents you share.

### Protect and check access

```sh
bloodypdf security protect numbered.pdf --password-file reader.txt --owner-password-file owner.txt --out protected.pdf
bloodypdf security open protected.pdf --password-file reader.txt --json
```

`security protect` (F-7001) uses AES-256, revision 6. The reader and owner passwords must differ. By default the PDF requests no printing, copying or editing. Use `--allow-print` or `--allow-copy` to permit those actions. Enforcement depends on the viewer. Keep the owner password private.

`security open` (F-7002) checks the password and reports the page count. For the two-page sample, expect `{"outcome":"opened","page_count":2}`. No viewer opens. Add `--out` only if you want to save an **unencrypted copy**. That operation requires the owner password and includes `unencrypted_copy` in the JSON `warnings` array.

The JSON reason `invalid_password_file` means the provider could not read a valid password from the file. Check the file format and permissions. For `duplicate_owner_password`, choose a different owner password. For `encrypted_input`, use `security open` with the owner password and `--out` to create an unencrypted copy before cleaning, protecting or signing. For `invalid_form`, check the PDF field structure before retrying. A `provider_timeout` means the operation exceeded 60 seconds and no copy was saved.

### Remove metadata or sign

`security clean` (F-7004) rewrites a copy without the trailer Info dictionary or catalog XMP. Protection retains those entries by default. Add `--clean-metadata` to `security protect` to remove both during protection. This is not redaction. Visible text, annotations, attachments and metadata inside images can remain.

`security sign` (F-7005) needs a password-protected PKCS#12 bundle of at most 16 MiB containing the signing certificate, matching private key and any needed intermediates. It accepts RSA keys of at least 2,048 bits or elliptic curve keys of at least 256 bits. It checks certificate dates and signing usage and adds an invisible detached PAdES signature with SHA-256. It does not request a trusted timestamp, check revocation or establish recipient trust. Verify the signature independently.

```sh
bloodypdf security clean numbered.pdf --out clean.pdf
bloodypdf security sign clean.pdf --p12 identity.p12 --password-file certificate.txt --out signed.pdf
```

Finish all edits before signing. Cleaning, protecting and signing each require an unsigned, unencrypted PDF. Changes that would invalidate a detected signature are refused, including a second signature or an unencrypted export of a signed PDF.

### Form and security results

A successful write reports `outcome` set to `saved`, the destination in `output` and the complete file size in `bytes`. Exit 0 means success. Exit 3 covers invalid arguments, invalid or unsupported inputs, rejected credentials and provider failures. Look for reasons such as `signature_would_be_invalidated`, `owner_password_required` or `provider_unavailable`. Exit 4 means the destination was unsafe, writing failed or the report could not be delivered. Exit 130 means cancellation. An interrupt may take time while the provider finishes. Check the destination after a late interruption or reporting failure before retrying.

## Read and inspect PDFs

This guide is for people building from source. The core `bloodypdf` program reports document properties, chapters and annotations, including form widgets. The optional `bloodypdf-read` program extracts text, words, tables and image positions, saves embedded images and searches text. Neither set of commands changes the input file.

### Inspect a document

These commands belong to `bloodypdf`. They accept one PDF of up to 512 MiB. Put `--json` after the filename for machine-readable output, or leave it out for plain text.

```text
bloodypdf inspect report.pdf --json
bloodypdf chapters report.pdf --json
bloodypdf annotations report.pdf --json
```

#### Properties and features

`inspect` returns the page count, document properties and an inventory of features. Every key is always present. A missing property is `null`. The result is printed on one line and is wrapped here for reading.

```json
{
  "page_count": 12,
  "title": "Annual report",
  "author": null,
  "subject": null,
  "keywords": null,
  "creator": null,
  "producer": null,
  "created": null,
  "modified": null,
  "inventory": {
    "outlines": true,
    "labels": false,
    "forms": false,
    "layers": false,
    "attachments": false,
    "annotations": true,
    "links": true,
    "signatures": false,
    "named_destinations": false,
    "structure": false,
    "metadata": true
  }
}
```

A `true` value for `signatures` reports presence. The command does not validate signatures.

#### Chapters

`chapters` lists titles with their first and last pages. Page numbers start at 1 and both ends are included.

```json
{"chapters":[{"title":"Introduction","first":1,"last":3},{"title":"Results","first":4,"last":12}]}
```

#### Annotations

`annotations` lists annotations in page order, including form widgets. Missing contents, names and values are `null`. An empty string means the entry exists and is empty.

```json
{"annotations":[{"page":1,"subtype":"Text","contents":"Check this total","name":null,"value":null},{"page":2,"subtype":"Widget","contents":null,"name":"city","value":"Oslo"}]}
```

Success exits with code 0. Bad arguments and unusable input exit with code 3. See [Results and exit codes](#results-and-exit-codes) for other commands.

### Build the reader

After [fetching dependencies](10-getting-started.md#build-from-source), run this command from the repository root. On Windows, name the output `bloodypdf-read.exe`.

```text
blood build reader.main --release --offline -o bloodypdf-read
```

The reader needs a PDFium library that you supply. Use the library from pypdfium2 5.15.2, which carries PDFium 159.0.8149.0, and place it in the same directory as the built program.

| System | Library file |
|---|---|
| macOS arm64 | `libpdfium.dylib` |
| Linux x64 and arm64 | `libpdfium.so` |
| Windows x64 | `pdfium.dll` |

Check the build from the directory that contains both files.

```text
./bloodypdf-read --help
./bloodypdf-read text report.pdf --page 1
```

The first command prints the usage text. The second reads page 1 through PDFium.

### Extract content

Each command in this table takes one PDF of up to 128 MiB and writes to standard output. Use `--page N` to limit the output to one page. Extraction still processes the whole file. Page numbers start at 1.

| Command | Output | Accepts `--region` |
|---|---|---|
| `text` | Plain text with a form feed between pages | Yes |
| `markdown` | Text with ruled and inferred tables as Markdown tables | Yes |
| `words` | JSON words with line numbers and bounds | Yes |
| `chars` | JSON Unicode code points with bounds | Yes |
| `tables` | JSON rows of ruled and inferred tables | Yes |
| `images` | JSON image positions | No |
| `classify` | JSON page kind, blank check and OCR areas | No |

```text
./bloodypdf-read markdown report.pdf
./bloodypdf-read words report.pdf --page 2 --region 0,0,612000,200000
./bloodypdf-read tables report.pdf --page 2
```

#### Reading order

`--order stored|position` applies to `text`, `markdown` and `words`. `stored` is the default and keeps the order of the file. `position` reads lines from top to bottom and words from left to right, and numbers lines from 1. A line with Hebrew or Arabic keeps its own reading order. Text in side-by-side columns is read across the columns. Use `--region` to read one column.

Text turned by 90, 180 or 270 degrees is read in its own direction, and `position` puts it last. Bounds always refer to the displayed page. Hebrew and Arabic are returned in reading order, while `chars` keeps the order of the file.

#### Form values and comments

`text` and `words` return what the page shows, which excludes comments and form values. `bloodypdf annotations` returns those with their page numbers. To combine them, join both results on `page`.

#### Coordinates and regions

Sizes and bounds use thousandths of a point, so 72,000 units make one inch. Bounds are `[left,top,right,bottom]`, measured from the top left of the visible page after cropping and rotation. A Letter page is 612000 wide and 792000 high. The reader ignores a page’s `UserUnit` scale.

`--region LEFT,TOP,RIGHT,BOTTOM` takes whole numbers without spaces. The word-based commands keep every whole word that overlaps the region. `chars` keeps each overlapping character. Touching an edge does not count as overlap.

#### JSON results

The JSON commands return a `pages` array. Each page has `page`, `width` and `height`, followed by the fields for that command. This is a `words` result.

```json
{"pages":[{"page":2,"width":612000,"height":792000,"words":[{"text":"Total","line":1,"bounds":[72000,72000,98000,82000]}]}]}
```

| Command | Added fields |
|---|---|
| `words` | `words`, each with `text`, `line` and `bounds` |
| `chars` | `chars`, each with a numeric `scalar` and `bounds` |
| `tables` | `rows`, each an array of cell strings |
| `images` | `images`, each with `ordinal` and `bounds` |
| `classify` | `kind`, `blank_candidate`, `ocr` and `ocr_reasons` |

`tables` puts all rows from a page in one array and does not mark where one table ends and the next begins. An empty cell is an empty string.

In a `classify` result, `ocr` is an array of bounds for areas that may need OCR. Each matching entry in `ocr_reasons` is `image_without_text` on a scan or `image_on_text_page` on a mixed page. These hints describe the page. A text layer may already cover an image. Both arrays can be empty. The reader does not run OCR. Treat `blank_candidate` as a hint and check the page before discarding it.

### Extract an embedded image

**The saved image can reveal pixels that the page hides with a mask or crop.** Inspect the PNG before sharing it.

```text
bloodypdf-read extract-image FILE --image N --page N --output NEW.png
```

All three options are required and can appear in any order after the file. `NEW.png` must not exist yet. Use `images` to find the `ordinal` of an image on the page, then pass it as `--image`.

```text
./bloodypdf-read images report.pdf --page 2
./bloodypdf-read extract-image report.pdf --image 1 --page 2 --output figure.png
```

| Option | Values |
|---|---|
| `--image` | 1 to 100000, counted among the occurrences listed by `images` for that page |
| `--page` | 1 to 10000, within the document |
| `--output` | Path of the new PNG file |

The PDF can be up to 128 MiB and the image up to 40 million pixels. The PNG holds decoded pixels at the embedded size. Page rotation, scaling, clipping and separate transparency masks are not applied, and the result can look different from the page.

On success, standard output has `Saved embedded image` and standard error has a warning about cropped or hidden pixels. This command has no `--json` option.

### Search text

`search` returns one match per call. Quote a query that contains spaces.

```text
./bloodypdf-read search report.pdf --query "Total due" --limit 80
```

```json
{"page":2,"offset":120,"excerpt":"Total due 42.00","next":"2:129"}
```

`offset` is a zero-based UTF-8 byte position in the extracted text of that page. Pass `next` back as `--cursor` to continue with the same query.

```text
./bloodypdf-read search report.pdf --query "Total due" --limit 80 --cursor 2:129
```

When no match remains, the result is `{"next":null}` with exit code 0. The last match can still carry a cursor, so continue until `next` is `null`.

Matching is literal and case-sensitive. `total due` does not match `Total due`, and characters such as `*` and `.` have no special meaning. Words on a line are joined by one space and lines by a newline. A query with a space therefore misses a phrase that wraps onto the next line. A match never spans two pages.

`--limit` sets the maximum excerpt size in bytes, from 1 to 65536. It defaults to 240 and must be at least as long as the query in bytes.

### Reader exit codes

| Exit | Meaning |
|---|---|
| 0 | The command finished. A search without a match also returns 0. |
| 3 | The arguments, file or request were refused. Standard error has the usage text or a reason. |
| 4 | Writing to standard output or saving an image failed. If standard error says the image was saved, the file exists. |
| 130 | `extract-image` was cancelled. |

Reader errors are plain text, even for commands that return JSON. Except in `extract-image`, a page or cursor outside the document returns `invalid_request_or_output_too_large`. So does a result above the 128 MiB output limit. Select one page to reduce a large result.

### Limits

- By default, text follows the order stored in the PDF, which can differ from the visual reading order. Columns, sidebars and unusual spacing can produce unexpected words or lines.
- Tables drawn with lines keep their cells, including wrapped text. A cell that spans several columns or rows appears in its first position and the others stay empty. Rows without text are left out. Other tables are inferred from word positions, where wrapped cells, spanning cells and narrow column gaps are not recognized, and some tables are missed.
- The reader estimates clips from rectangular bounds and can miss holes in a clip, so results can include content that a viewer does not show.
- Content on layers that are off when the file opens is left out of every command, and hidden images are not numbered. A page with nothing else on it counts as a blank candidate. If the layers cannot be checked, for example in an encrypted or damaged file, the reader still works and prints `Warning, hidden layers could not be checked, so the result may include content that is not visible` on standard error.
- A layer whose usage settings ask for it to be off, without a rule in the document that applies them, counts as visible. Some viewers hide it.
- Text inside scanned images is unavailable unless a scanner already added it as an invisible layer. That text is read, and the page is reported as `mixed` so that its images are still offered for OCR. Other invisible text is left out. If a page has too much scanned text to check, the reader leaves some out and prints a warning.
- Some PDFs are refused or only partly described. Check important results against the original document.

These commands do not redact anything. Extracted text, images, properties and annotations can contain private information, including content that is not visible on the page. Review the output before sharing it.
