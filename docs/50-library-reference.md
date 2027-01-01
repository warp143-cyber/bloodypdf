# Blood library reference

This page describes the core `bloodypdf` library in v0.4.0 for Blood 0.0.30. For form filling and document protection, see the [CLI reference](40-cli-reference.md#forms-and-page-labels) and [Document Tools guide](12-document-tools.md). Names, fields and behavior may still change.

## Who should use it?

If you are writing a Blood application, import the core `bloodypdf` package to work with page selections and document data directly. If you are writing a shell script or need a separate process, use the [CLI](40-cli-reference.md). Other language bindings will have their own packages. Neither use case requires a desktop installation.

For basic page copying inside Blood, the [official PDF package](https://github.com/anomalyco/blood/blob/v0.0.30/pkg/pdf/README.md) already works with in-memory data. BloodyPDF adds a shared way to combine photos and page selections, enforce quality bounds and explain size decisions.

## Build the example

Create an empty folder outside the checkout. Copy `package.lock`, [libs/bloodypdf](../libs/bloodypdf) and the [consumer manifest](../tests/fixtures/consumer/package.blood) into it, keeping the same relative paths. Save the example below as `tests/fixtures/consumer/src/main.blood`. The manifest grants file and console access to the example and points directly to the core library.

Create `workspace.blood` at the root of the new folder.

```blood
Workspace {
    toolchain: "0.0.30"
    members: ["libs/bloodypdf", "tests/fixtures/consumer"]
}
```

With Blood 0.0.30, run `blood pkg fetch` and then `blood build consumer.main --release --offline -o consumer` in that folder. Put `photo.jpg` and a PDF named `statement.pdf` with at least two pages there. Run `./consumer` to print the measured size. On Windows, name the executable `consumer.exe` and run `.\consumer.exe`.

## Prepare a document

Pass a `Job` to `prepare`. The library works offline and in memory. Your application reads the inputs and saves the result.

This example places a photo before pages 2 and 1 of a PDF, with a limit of 2 MB. It reports the final size and any warnings without writing a file. Use the `bloodypdf` dependency and the `.Fs` and `.Stdio` capabilities. If either file cannot be read, this example returns 3 without printing a diagnostic.

```blood
namespace consumer

pub fn main() -> u8 needs { std.sys.Fs, std.sys.Stdio } {
    let photo = std.sys.Fs.read("photo.jpg") ?? return 3
    let statement = std.sys.Fs.read("statement.pdf") ?? return 3
    let sources: Vec<bloodypdf.Source> = Vec.new()
    sources.push(bloodypdf.Source { name: "photo.jpg", bytes: photo })
    sources.push(bloodypdf.Source { name: "statement.pdf", bytes: statement, selection: .Some("2,1") })

    let result = bloodypdf.prepare(bloodypdf.Job {
        sources: sources,
        limit_bytes: .Some(2000000),
        photos: bloodypdf.PhotoSettings { grayscale: true, dpi: .Some(150) },
    })
    match result {
        .Ready { bytes, warnings, .. } => {
            let size = bytes.len()
            std.sys.Stdio.write_out(std.bytes.of_str("$size bytes\n")) ?? return 4
            for i in 0..warnings.len() { std.sys.Stdio.eprintln(warnings[i]) }
            0
        }
        .LimitMissed { actual_bytes, limit_bytes } => {
            std.sys.Stdio.eprintln("Smallest attempt $actual_bytes bytes, limit $limit_bytes bytes")
            2
        }
        .InvalidInput { reason, path } => {
            std.sys.Stdio.eprintln("$reason $path")
            3
        }
    }
}
```

The 150 DPI limit usually leaves the photo unchanged in size because the example places it at 72 DPI. To fit it on A4 and limit the resolution there, add `layout: .Some(bloodypdf.LayoutOptions {})` to `PhotoSettings`.

### Inputs

| `Source` field | Default | Meaning |
|---|---|---|
| `name` | Required | Identifies the input in errors. The library does not open it as a path. |
| `bytes` | Required | The complete JPEG, PNG or PDF data. |
| `selection` | `.None` | One-based PDF pages in output order, such as `.Some("2,1")`. `.None` keeps every page. A selection on a photo returns `page_missing`, or `invalid_page_selection` when the list cannot be read. |
| `view` | `PageView {}` | Turns and crops every page of this input. See [page views](#page-views). |
| `converted_photo` | `false` | Marks a HEIC or WebP photo already converted to lossless PNG. |

| `Job` field | Default | Meaning |
|---|---|---|
| `sources` | Required | Inputs in output order. |
| `limit_bytes` | `.None` | Largest accepted output, in bytes. |
| `quality_floor` | `55` | Lowest lossy quality to try, from 1 to 100. |
| `max_edge` | `.None` | Largest photo side in pixels. |
| `photos` | `PhotoSettings {}` | Settings for every photo in the job. |
| `streams` | `.Keep` | Whether to compress eligible raw streams. See [resource reuse and stream compression](#resource-reuse-and-stream-compression). |

The combined originals can use up to 512 MiB. Each photo can have up to 40 million pixels.

### Results

| Result | Fields | What to do |
|---|---|---|
| `Ready` | `bytes`, `page_count`, `limit_bytes`, `warnings` | Save the bytes and show any warnings. The actual size is `bytes.len()`. |
| `LimitMissed` | `actual_bytes`, `limit_bytes` | Show the smallest attempted size. Ask before lowering quality or raising the limit. No document bytes are returned. |
| `InvalidInput` | `reason`, `path` | Show the reason and the affected source name. The name is empty when no source applies. |

Reasons include `file_missing`, `page_missing`, `invalid_page_selection`, `input_too_large`, `decode_failed`, `unsupported_pdf`, `invalid_layout` and `invalid_crop`. An out-of-range `quality_floor` or a `max_edge` of 0 returns `decode_failed` with the first source name.

A size estimate can help with preview. Only the completed output can establish that the limit was met.

### Page views

`PageView` changes how pages are shown and never their content.

| Field | Default | Meaning |
|---|---|---|
| `turns` | `0` | Clockwise quarter turns, from 0 to 3, added to the rotation a page already has. |
| `crop` | `.None` | A `CropRect` in whole points from the top left of the displayed page after turning. The hidden part stays in the file, and the result has a warning. |

`page_size(data, number, view)` returns the displayed width and height of one page in points, or `.None` when the page or the view is not usable. Call it to check a crop before you prepare a document.

## Photo settings

`PhotoSettings` affects photo pages. Imported PDF pages keep their own size and content.

| Field | Default | Meaning |
|---|---|---|
| `layout` | `.None` | Sheet size, orientation, margin, alignment and fit. `LayoutOptions {}` selects A4 with automatic orientation, zero margin and a centered fit. |
| `per_sheet` | `1` | Use `2` to pair neighboring photos. A PDF between photos ends the pair. |
| `dpi` | `.None` | Limits the pixels kept for each placed inch. Never adds pixels. |
| `source_dpi` | `72` | Sets the original physical size of the photo. |
| `turns` | `0` | Clockwise quarter turns, from 0 to 3. |
| `crop` | `.None` | A `CropRect` with `x`, `y`, `width` and `height` in whole pixels, measured from the top left after turning. |
| `grayscale` | `false` | Removes color. |
| `preset` | `.Auto` | Chooses how photo data may be compressed. |

Without a layout, a single photo uses its original physical size up to the page size limit. Specify `LayoutOptions.margin` and custom paper dimensions in points. An inch is 72 points. A 10 mm margin is about 28.35 points. The [CLI](40-cli-reference.md#photo-and-layout-controls) converts millimeter values for you.

To accept the same photo flags as the CLI, start with `bloodypdf.PhotoFlags {}`. Call `photo_flag_arity(name)` to learn how many values a flag takes, then `set_photo_flag(mut flags, name, value)` to apply it. The call returns `false` for a repeated or malformed flag. Pass `flags.settings` as `Job.photos`.

### Compression presets

| Preset | Behavior |
|---|---|
| `.Auto` | Tries the output without a lossy quality first. If the limit is missed, it can retry JPEG photos and opaque converted photos at 85, 70 and 55. |
| `.Lossless` | Never uses a lossy quality. A result above the limit returns `LimitMissed`. |
| `.Lossy` | Starts at quality 85, or at `quality_floor` when that is higher. It can then try 70 and 55 to meet a limit. |

No retry goes below `quality_floor`. Resizing, cropping and grayscale still change pixels under `.Lossless` when you request them. A reused JPEG can retain embedded metadata such as location.

### Warnings

`photo_warnings(settings)` returns the warnings for the chosen settings, so you can show them before export. The `.Lossy` preset returns exactly one warning.

```text
Detail may be lost
```

`.Auto` and `.Lossless` return an empty list. An automatic quality retry under `.Auto` adds no warning. `Ready.warnings` includes these photo warnings when the output has a photo. It can also report changes to [imported PDF content](#what-a-saved-pdf-keeps).

## HEIC and WebP photos

The core package decodes JPEG and PNG. The optional `photocodec` package converts still HEIC and WebP photos to lossless PNG before you call `prepare`. It needs a build with the extra decoders. Animated WebP files are refused.

Use `photocodec.new_budget()` once per job. Inside a `provide { photocodec.PhotoDecoder } { .. }` block, pass each input to `photocodec.normalize(mut budget, move raw)`. The budget tracks total bytes before and after conversion separately. Both totals must fit within 512 MiB.

On `.Ready { bytes, converted_photo }`, pass both fields to `bloodypdf.Source`. The flag lets `.Auto` compress an opaque converted photo to meet a limit. Handle missing decoders, damaged images and budget failures before calling `prepare`.

## Reorder without copying originals

Editors can call `prepare_photos` with shared sources and a list of `SourceRun` values. Each run names a source by its zero-based index and carries its own `selection` and `view`. `Source.selection` and `Source.view` are ignored. Runs can repeat or omit a source, and each source in use counts once toward the input limit.

Set `single_sheet` on a run to keep its photo on its own sheet. Neither neighbor can share that sheet. Pairing resumes with the following run. `prepare_runs` does the same work with default photo settings. Both return the same `Result` as `prepare`. An empty run list or an unknown source index returns `file_missing` with an empty name.

This example moves page 1 of a two-page PDF behind a photo. Here, `sources` holds the PDF at index 0 and the photo at index 1.

```blood
let runs: Vec<bloodypdf.SourceRun> = Vec.new()
runs.push(bloodypdf.SourceRun { source: 0, selection: .Some("2") })
runs.push(bloodypdf.SourceRun { source: 1, selection: .None })
runs.push(bloodypdf.SourceRun { source: 0, selection: .Some("1") })
let result = bloodypdf.prepare_runs(sources.view_of(), runs.view_of(), .None, 55, .None)
```

The two PDF runs cover every page of source 0 together, so its supported document attachments are kept.

## Resource reuse and stream compression

`prepare`, `prepare_runs`, `prepare_photos` and `prepare_with_streams` store matching images and fonts once when that makes the output smaller. This happens in both stream modes. `StreamMode` controls only the additional compression of raw streams.

| `StreamMode` | Behavior |
|---|---|
| `.Keep` | Adds no stream compression. This is the default for `Job.streams` and the mode used by `prepare_runs` and `prepare_photos`. |
| `.Compress` | Also applies lossless Flate compression to eligible raw streams. |

Set `Job.streams` when you call `prepare`. For shared sources and runs, call `prepare_with_streams`. It takes the arguments of `prepare_photos` followed by a required `StreamMode`, and returns the same `Result`.

```blood
let result = bloodypdf.prepare_with_streams(
    sources.view_of(), runs.view_of(), .None, 55, .None,
    bloodypdf.PhotoSettings {}, .Compress,
)
```

Both steps finish before the output is compared with `limit_bytes`. They do not change the photo quality rules and add no warnings. The split functions take no `StreamMode` and do not run these steps.

### What is eligible

| Step | Included | Left as is |
|---|---|---|
| Reuse | Images with identical encoded data and equivalent dictionaries. Type 0, Type 1, MMType1, TrueType and CID fonts with equivalent dictionaries. | Type 3 fonts, form XObjects, resources with structure tree links or external data, and dictionaries with repeated keys, more than 64 entries or keys above 127 bytes. |
| Compression | Page content streams and images without a filter, decode parameters or external data. The declared length must match the data. | Streams that already have a filter, form XObjects, font programs and attachments. |

The order of top-level dictionary keys does not matter for reuse. Images can share a resource when their mask references point to equivalent image objects. Other indirect references must point to the same object. Fonts with separate descriptors can remain distinct. Importing the same PDF as two sources can therefore still leave duplicates.

### What stays exact

Reuse compares the complete encoded data and dictionaries before it shares an object. It redirects references without decoding or re-encoding the stream data. Compression keeps the decoded bytes of each stream identical and is used only where it makes the stored object smaller. A saved PDF can have different bytes from its source.

With the same library build, input bytes, run order and settings, the output bytes are the same each time. A different build may produce different bytes.

### Processing limits

Compression handles raw streams of up to 64 MiB each and 256 MiB in total for each output attempt. A stream beyond either limit stays raw, and a later one can still be compressed if it fits. A very complex document can also leave its remaining streams raw. The library does not report skipped streams.

Resource sharing accepts up to 1,000,000 cross-reference entries, including the reserved entry for object zero. Exceeding this limit or the comparison budget skips sharing. If the content scan reaches its work limit, the library skips compression and retains any savings from sharing. These limits apply to the optional steps. Malformed input can still fail the job.

## What a saved PDF keeps

`prepare`, `prepare_runs`, `prepare_photos` and `prepare_with_streams` follow the same rules for imported PDFs. `prepare` treats each entry in `Job.sources` as one run. Keep the originals and show every warning, because unsupported content may be missing from the output.

| Content | In the output |
|---|---|
| Document attachments | Supported attachments are kept when the runs of a source cover all its pages. |
| Bookmarks | Supported bookmarks to selected pages are kept and open with page fit. |
| Page labels | Supported labels follow their source pages. |
| Links | Links without an available local target are removed and counted in a warning. Named destinations may be lost. |
| Form fields | Supported fields are kept. Other form settings may be incomplete. |
| Layers | Supported visibility and locks are kept in a flat list. |
| Info entries and XMP metadata | Omitted. |
| Digital signatures | Do not remain valid. |
| Accessibility structure | May be lost. |

### Document attachments

An attachment can describe any page, so a partial selection omits the document attachments of that source. Coverage is the union of all runs with the same source index. Page order does not matter, and a repeated page does not replace a missing one. A fully covered source contributes its attachments once, however many runs use it.

Coverage is never shared between indexes. If the same PDF appears as two sources, each one must be fully covered on its own. If both are, the attachments appear twice.

Names, descriptions, media types and sizes are kept when usable. Repeated names are numbered, such as `report (2).pdf`. These cases are left out with a warning.

- Streams that use external data, decode parameters or any filter other than a single `FlateDecode`
- Attachments beyond a total of 1,024 files or 64 MiB across all sources
- Associated file entries and portfolio settings in the document catalog

### Bookmarks and page labels

Bookmarks are collected separately for each run, so a source used in several runs can add the same bookmark more than once. Within a run, a bookmark to a repeated page opens the first copy. When a parent bookmark is dropped, its kept children move up to the nearest kept ancestor.

If no run contributes a supported label, the output has no page labels. Otherwise, pages without a source label use their output page number. This includes photos and runs whose labels are unsupported.

### Links across selections

Explicit local destinations prefer a copy in the same run. If that run omits the target, the editor uses the first copy in any other run of the same source index. Separate indexes never share targets, even if their bytes are identical. This fallback handles page references in a link destination or a local GoTo action. It does not resolve a name.

### Repeated form fields

When top-level fields in the output share a name, the first keeps it and later ones are numbered. The second `Code` becomes `Code (2)` and is a separate field with its own value. Fields below it keep their partial names, so `Customer.Code` can become `Customer (2).Code`. Code that reads values by field name must expect these names.

When combining forms, the library keeps supported standard fonts, default appearance strings and alignment for each source. Individual field settings take precedence. If any retained form requests appearance generation, the combined form requests it too. Check edited values in your viewer, especially when a file uses custom fonts or relies on a script.

The form can also keep simple embedded Type 1C and TrueType fonts with supported widths, metrics and encodings. The library copies up to 64 MiB of font program streams per output, including stream headers. It accepts raw or Flate-compressed data. Complex fonts and fonts with a separate `ToUnicode` map can lose their appearance when edited. Test the form before distributing a copy.

Repeating a page copies its fields. Widgets for the same field on the copy share one value, independent of the original. A save can fail if copying a button group would change the meaning of its options.

### Layers

Each run keeps its own layer settings. Layers with the same name in different inputs, or in separate runs of one input, are not linked. The first keeps its name and later ones are numbered, such as `Plan (2)`. One can be hidden or locked while the other is not.

Alternate layer configurations and radio groups are omitted with a warning. A PDF with ambiguous layer names or automatic visibility rules is refused.

### Notices and failures

Warnings name the kind of content but not the source. Most describe the whole source, so they can appear even when the selected pages do not use that content.

Damaged structures and exceeded processing limits return `unsupported_pdf` instead of a partial document. If this happens after the pages are combined, `path` names the source of the first run, which may not be the cause.

## Append pages directly

`append_pdf(mut writer, data, selection)` copies pages into a `pdf.Writer` that you manage and returns the number of pages added. Pages follow the selection order, including repeats. `.None` selects every page.

```blood
pub fn append_pdf(mut writer: pdf.Writer, data: [u8], selection: Option<str>) -> u64 fails { pdf.Error }
```

This function copies pages only. It does not rebuild bookmarks, page labels, document attachments, form settings or layer controls. It does not repair links, rename fields or report what was lost. It refuses every PDF with layer settings, even when the selected pages do not use them. Use `prepare` or `prepare_runs` when any of this matters.

Call `pdf.finish_pdf` after the last append. An invalid selection or a layered PDF fails before anything is written. Discard the writer after any other failure, because it may hold part of the input.

## Read a document

These functions take the complete PDF as `[u8]` and leave it unchanged. Each one can fail with `pdf.Error` and never returns a partial result.

| Function | Returns |
|---|---|
| `properties(data)` | `DocumentProperties` with the page count and Info entries |
| `inventory(data)` | `Inventory` with one `bool` per document feature |
| `annotations(data)` | `Vec<Annotation>` in page order |
| `chapters(data)` | `Vec<Chapter>` with page ranges from top-level bookmarks |

Handle the error where you make the call. In this example, `data` is a `Vec<u8>` that holds the PDF.

```blood
match (try bloodypdf.chapters(data.view_of())) {
    .Ok(found) => {
        for i in 0..found.len() {
            std.sys.Stdio.eprintln("${found[i].title} ${found[i].first}-${found[i].last}")
        }
    }
    .Err(_) => { std.sys.Stdio.eprintln("Could not read chapters") }
}
```

### Properties

`DocumentProperties` has `page_count` and the optional text fields `title`, `author`, `subject`, `keywords`, `creator`, `producer`, `created` and `modified`. A field is `.None` when the entry is absent, null or not text. Dates keep their PDF spelling, such as `D:20240131120000Z`. An entry above 65,536 encoded bytes fails with `LimitExceeded`.

### Inventory

`Inventory` has the fields `outlines`, `labels`, `forms`, `layers`, `attachments`, `annotations`, `links`, `signatures`, `named_destinations`, `structure` and `metadata`. Use it to see what a page copy may lose.

`annotations` includes links and form widgets. `signatures` can be `true` for an unsigned signature field, and nothing is validated. `metadata` covers both XMP metadata and the Info dictionary.

### Annotations

| `Annotation` field | Meaning |
|---|---|
| `page` | One-based page number. |
| `subtype` | Name without its slash, such as `Text`. Empty when missing or not a name. |
| `contents` | Optional text of the annotation. |
| `name` | Optional full field name of a widget, such as `address.street`. |
| `value` | Optional text or name value of a widget, which may come from a parent field. Other value types give `.None`. |

Each text can have up to 65,536 encoded bytes, with 16 MiB in total. Cyclic or very deep field chains fail.

### Chapters

`Chapter` has `title`, `first` and `last`. Pages are one-based and both ends are included. Chapters follow page order. Pages before the first bookmark become `Front matter`. When several bookmarks share a page, the first one in the outline names the chapter. Nested bookmarks are ignored.

The call fails when there are no bookmarks or when any top-level bookmark lacks a direct page destination. Named destinations are not supported here. A document can have up to 4,096 top-level bookmarks with 1 MiB of title text.

## Split a document

**Keep the original PDF and review every part.** Unsupported content may be missing from a part. Splitting does not redact anything, and a part can still contain hidden or private data.

### Split before a page

`split(source, before)` starts the second part at the one-based page `before`. It ignores `Source.selection`.

`split_at(source, positions)` starts a new part at each one-based page in an increasing list of up to 1,023 positions, and returns every part or the first problem.

| `SplitResult` | Fields |
|---|---|
| `Parts` | `first` and `second` hold the bytes of each part. `page_count` covers both parts. |
| `InvalidInput` | `reason` is `page_missing` or `unsupported_pdf`. `path` is the source name. |

`split` does not report losses. `split_with_warnings` returns the same result and also appends loss warnings to your list on success.

```blood
pub fn split_with_warnings(source: Source, before: u64, mut warnings: Vec<str>) -> SplitResult
```

```blood
let warnings: Vec<str> = []
let result = bloodypdf.split_with_warnings(source, 3, mut warnings)
```

Prefer it when a person will use the parts, and show them every warning.

### Split at bookmarks

`split_bookmarks(data)` writes one PDF for each range that `chapters` returns. It fails with `pdf.Error` under the same bookmark rules. The result is a `BookParts` value.

| Field | Meaning |
|---|---|
| `ranges` | The `Chapter` values in page order. |
| `files` | The PDF bytes. `files[i]` holds the pages of `ranges[i]`. |
| `warnings` | Possible losses to show. A successful split always returns at least one. |

A split can create up to 1,024 parts totaling 512 MiB. Large documents with many chapters can reach a processing limit sooner.

### What the parts keep

Both split modes keep the same kinds of content.

| Content | In each part |
|---|---|
| Bookmarks | Supported bookmarks to pages in the part are kept and open with page fit. |
| Page labels | Supported labels are kept. |
| Form fields | Supported text fields with widgets in the part are kept. Other form settings may be incomplete. |
| Links | Supported links are kept when their target page is in the part. Links without an available local target are removed. |
| Info title and author | Omitted. |
| Document-level attachments | Omitted. |
| Digital signatures | Do not remain valid. |

Both split modes keep supported layer visibility and locks. The controls appear in a flat list. Named destinations, accessibility structure and other annotations may be lost or incomplete. These rules apply only to splitting. Saved selections follow [their own rules](#what-a-saved-pdf-keeps).

## Current limits

`prepare` returns once the job finishes. It has no cancel parameter or progress callback. The library never modifies source files. An application should be able to complete the [submission exercise](10-getting-started.md) offline without starting the desktop interface.
