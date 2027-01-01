# Architecture

BloodyPDF v0.4.0 uses Blood 0.0.30. For page assembly, the desktop app and CLI call the same Blood library. Equivalent inputs and settings should give the same page order, page sizes, output byte counts and warnings in every interface.

| Component | Responsibility |
|---|---|
| Desktop workspace (F-9007) | Open files, present thumbnails and selection, handle edits with undo and redo, and save a copy |
| [CLI](40-cli-reference.md) (F-9003) | Read arguments and files, save safely and report outcomes to scripts |
| [Library](50-library-reference.md) (F-9002) | Validate inputs, apply page operations, lay out and optimize photos, produce output bytes and measure them |
| [Reader](40-cli-reference.md#build-the-reader) | Use PDFium to extract text, tables and images and search documents |
| Optional photo converter | Turn still HEIC and WebP photos into lossless PNG before the library runs |
| Shared output component | Check destinations and save a separate copy for both apps |

For example, when the user sets a size limit, the interface passes it to the library. The library measures the finished document and reports whether it fits. The desktop app shows the result in its window. The CLI reports the outcome and byte count to the caller.

## CLI automation

`prepare` can take one input from stdin and write a completed PDF to stdout. When stdout carries the PDF, the CLI sends diagnostics and JSON to stderr. Both file and stream inputs count toward the same job budget.

A [batch](40-cli-reference.md#prepare-a-batch) expands folders before creating an output directory. The CLI reads and normalizes a group of inputs, then gives each one to a separate library job. Blood’s task pool prepares the group in parallel when requested. The CLI saves each successful result and reports every outcome in input order. A failed job leaves a gap in the output numbering.

[Saved settings](40-cli-reference.md#reuse-settings) hold only shared preparation options. Save and load use the same validators as explicit arguments. The caller supplies the files, output location, job count and report format on each run.

## Forms and document protection

[Document Tools](12-document-tools.md) runs in its own Python process. The native app can start the window without loading a PDF. The window works on files selected there, independently of the desktop workspace and its undo history. It invokes the same CLI that scripts use and reads the JSON result. For form validation and filling it passes a temporary file containing the answers. The window removes the temporary directory when the job finishes.

The CLI uses [the forms package](../libs/forms/package.blood) to inspect and validate fields, build appearances and draw page labels. The [revision writer](../libs/revisions/package.blood) appends changes to the original bytes. Earlier field values can survive in both editable and flattened copies.

For security commands, the CLI starts [the local provider](../libs/protection/pyproject.toml) with the configured Python interpreter in isolated mode. It passes file paths for the source PDF and any credentials. The provider returns a completed PDF or the authenticated page count. Only the CLI receives the destination and saves the copy. The provider does not download dependencies or contact a signing service during a job.

## One job across systems

The caller supplies ordered inputs, selected pages, photo settings, quality bounds and an optional byte limit. The library works in memory and returns either a finished PDF with its warnings or a specific failure. A missed limit returns the smallest attempted size without document bytes.

1. The app reads the original files.
2. In a build with the extra decoders, the converter normalizes HEIC and WebP photos. JPEG, PNG and PDF inputs need no conversion.
3. The library applies the page order and photo settings, then builds and measures the PDF.
4. The app saves a successful result as a new copy and reports the outcome.

Rules for sheet size, margins, fit, cropping, resolution and compression belong in the library. Each app translates its own controls or flags into those settings. The library also supplies the `Detail may be lost` warning for the lossy preset, so both apps can use the same text.

Page edits follow the same path. Suppose a workspace holds photo A, statement page 2, photo B, statement page 5 and photo C. Moving C first, deleting A and duplicating B gives C, page 2, B, B and page 5. The library can build that order from the original inputs, using B twice.

OS-specific paths, dialogs, page previews and package loading stay outside the in-memory library. The library reuses [Blood’s PDF package](https://github.com/anomalyco/blood/blob/v0.0.30/pkg/pdf/README.md) for supported page operations and returns explicit errors for unsupported documents. Rendering and additional photo decoders are separate components. The [CLI and library](../ROADMAP.md#first-release) run without a window system, HEIC decoder or browser.

## Proposed downloads

These packages are planned.

| You want to… | Choose | What you need |
|---|---|---|
| Run PDF commands or automate a job | CLI only | A prebuilt executable for your OS and CPU. No repository checkout, Blood compiler or desktop application. |
| Embed page operations in a Blood application | Core library | The versioned library package and its declared dependencies. No app entry points or GUI. |
| Work visually and run commands | Full bundle | The desktop app, matching CLI and supported local engines for that release in one bundle. |
| Add a specialized workflow | Optional component | Install only the relevant renderer, codec or document tool with its required dependencies. Language bindings ship through their own ecosystems. |

The desktop app and CLI each depend directly on the library. The core never imports the desktop, CLI, HTML engine or a platform renderer.

A future installation should list its available operations. If the user requests a missing capability, identify the component needed before writing any files. Do not fetch code during a document job.

Core operations must work offline and preserve originals. A change to shared behavior belongs in the library and needs a [test](60-testing.md) that checks agreement across interfaces.
