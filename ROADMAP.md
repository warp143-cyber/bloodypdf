# BloodyPDF roadmap

BloodyPDF v0.3.0 covers stages 0 through 3. [Build from source](docs/10-getting-started.md#build-from-source) to use the CLI, Blood library, desktop app or separate PDF reader. Stages 4 through 6 and [prebuilt downloads](#planned-downloads) are planned.

## First release

Prepare one upload offline. Given three photos and a five-page statement, the desktop app, command-line tool and Blood library can create the same five-page PDF.

**Photo A → statement page 2 → photo B → statement page 5 → photo C**

BloodyPDF adjusts newly added photos, preserves selectable text and graphics on imported pages, and checks the finished file against a 2 MB limit. If the file still exceeds 2,000,000 bytes at the chosen quality floor, the CLI reports the smallest size it tried and exits with code 2. A script can distinguish that outcome from a broken input. Existing PDF pages alone may already exceed the limit.

## What to expect with each release

Starting with v0.3.0, we plan to show one task you can repeat, explain how we tested it and invite a specific contribution. The first example is the five-page upload above. Can you still read the small print after the file fits under 2 MB?

- **Try it.** Follow a short demo and screenshots in the README. The [release notes](CHANGELOG.md) will identify what works, what still needs testing and how to get the build.
- **Check the result.** Repeat the [benchmark](docs/70-benchmarks.md) with synthetic files. For v0.3.0, compare final bytes, page order and readability, including a limit the document cannot meet.
- **Help improve Blood.** [Contribute a test case](CONTRIBUTING.md) that another PDF project can reuse. When a problem belongs in Blood or a dependency, we plan to share a minimal example or fix with its maintainers.
- **Follow the work.** Each milestone will include a short technical note and a question for the community. We’ll link follow-up results from the release notes.

## Phase one

| Stage | What becomes possible | How to check it |
|---|---|---|
| 0. Prove portability | Build and run a small PDF job on all three systems. Try native file selection and preview early. | Reopen the same four pages in the same order on each system. Record desktop gaps separately. |
| 1. Prepare an upload | Use the standalone CLI or Blood library with JPEG, PNG and selected PDF pages. Merge, split, reorder and target a size. | Run the five-page job above with a feasible limit and an impossible one. Verify the original files and machine-readable results. |
| 2. Work visually | Arrange pages, crop, rotate, undo, compare detail and export. The [optional photo build](packaging/photocodec/README.md) adds HEIC and WebP. | Complete the [submission exercise](docs/10-getting-started.md) offline on each desktop. Match the CLI page order and size decision. |
| 3. Read and automate | Extract text, tables, images and Markdown, search, identify scans, preserve navigation and process folders. | Run a batch with a damaged file in the middle. Verify the next result and the order of diagnostics. |
| 4. Complete documents | Fill and flatten forms, number pages, manage metadata, open protected files, protect or sign copies. | Reject invalid fields without a partial write. Check protected and signed copies independently. |
| 5. Generate documents | Print HTML and CSS with multilingual text, accessible and archival output, attachments and invoices. | Compare layout and text with references. Validate each claimed profile independently. |
| 6. Connect other applications | Add a browser studio, WebAssembly, JavaScript and TypeScript, Python and .NET packages. Complete distribution checks. | Repeat a shared job from clean installations. Check upgrades, removal and every remaining phase-one requirement. |

A stage can take several releases. [Every P0 feature](docs/20-features.md) remains required for phase one. The [stage assignments](docs/61-phase-one.md#stage-assignments) show where to contribute. A missing platform or a failed check stays visible until resolved.

## Planned downloads

| System | CLI only | Desktop bundle with CLI |
|---|---|---|
| Windows x64 | ZIP with a native `.exe` | Signed installer |
| macOS 27 on Apple silicon | Native executable in an archive | Signed, notarized app in a DMG |
| Ubuntu 26.04 LTS x64 | Native executable in an archive | Debian package |

We run [Windows release checks](docs/60-testing.md#platform-checks) on Windows 11 x64.

Ubuntu 26.04 LTS on ARM64 is also a phase-one target for the CLI and library. We will list the exact OS versions, CPU requirements and tested capabilities for each download. See [architecture](docs/30-architecture.md) for package boundaries and [platform checks](docs/60-testing.md#platform-checks) for the evidence required. We plan to offer standalone packages for people who do not build from source.

## Later possibilities

Full OCR, editing existing paragraphs, Office conversion and a local REST API remain proposals. See [Contributing](CONTRIBUTING.md) to suggest a use case or a test.

[Back to BloodyPDF](README.md)
