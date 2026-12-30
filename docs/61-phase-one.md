# Phase-one acceptance guide

All P0 outcomes in the [feature catalogue](20-features.md) are required across the phase. An individual download only needs the checks relevant to its advertised features. These exercises describe how to demonstrate them in development and future builds. The product is still under development, and this guide does not record which features have passed. Use synthetic inputs with known answers. Record the build, target, command or interaction, expected result, measured result and evidence for every feature ID. A prototype or upstream demo alone cannot close a feature.

## Stage assignments

Use the [roadmap](../ROADMAP.md) for the sequence. Each P0 ID has one stage responsible for demonstrating it. Stage 0 tests portability. It closes no feature. Apply source protection, offline operation, input limits, failure recovery and installation checks from the first build onward, even when the complete feature needs later work. Repeat earlier checks whenever a new interface or engine uses them.

| Stage | P0 features to demonstrate |
|---|---|
| 1 | F-1001, F-1002, F-1005, F-2001, F-2002, F-2004, F-3001, F-3005, F-3012, F-9001, F-9002, F-9003, F-9004, F-9005, F-9006 |
| 2 | F-1003, F-1004, F-1006, F-1007, F-1008, F-1009, F-1011, F-2003, F-2005, F-2006, F-2007, F-2008, F-2009, F-2010, F-2018, F-3002, F-3003, F-3004, F-3006, F-3007, F-3008, F-4001, F-4002, F-9007 |
| 3 | F-2013, F-2015, F-2017, F-3011, F-3013, F-4003, F-4004, F-4007, F-4010, F-4011, F-4012, F-4013, F-4014, F-7003, F-8001, F-8002, F-8006, F-9009 |
| 4 | F-5007, F-5008, F-5009, F-5010, F-5014, F-7001, F-7002, F-7004, F-7005 |
| 5 | F-1015, F-1017, F-1018, F-1019, F-1020, F-1021, F-1022, F-1023, F-1024, F-1025, F-7007 |
| 6 | F-1026, F-8007, F-8008, F-8009, F-8010, F-9008 |

Before accepting a stage, link every assigned ID to a passing fixture and [platform record](60-testing.md#platform-checks). A missing required test or a failure on a required platform keeps the stage open. The full exercises below span several stages.

## Prepare one upload offline

At stage 1, start with two JPEGs and a transparent PNG. Verify the CLI and Blood library against a feasible target, an impossible target and an input with imported pages that already exceed the limit. Confirm that imported content stays intact.

At stage 2, run the [submission exercise](10-getting-started.md) in the desktop workspace and repeat it through the CLI and library. Use a rotated HEIC, a JPEG and a transparent PNG. Repeat with WebP. Inspect thumbnails, undo a crop and a deletion, duplicate a page and reorder the set. Test sheet layouts, page geometry, margins and fit options. Check text selection and vector detail after reopening. Compare JPEG and PNG page exports with a second reader.

Exercise the [size boundaries](60-testing.md) and save a readable copy. Compare lossless and lossy settings, resolution, grayscale, JPEG passthrough, color and transparency. Check original, predicted and actual sizes. Cancel a write, test a conflicting destination and force a limit miss. Verify that the originals remain intact.

## Generate documents

- Print an invoice, a long table and a multilingual report from HTML and CSS. Verify spans, repeating table headers, flex and grid placement, floats, columns, print media, breaks, named and facing pages, headers, footers, page numbers and totals. Exercise all 16 page margin boxes.
- Check custom fonts, ligatures, right-to-left and vertical text, Unicode copy and paste, variable fonts, emoji and hyphenation. Compare line breaks and positions with a pinned print reference. Check gradients, shadows, transforms, clipping, SVG and alpha against reference images.
- Exercise local and supplied assets, image downsampling, font fallback and warnings for unsupported inputs. Include keyboard-accessible live preview and at least 13 usable browser examples. Core generation must work without fetching resources or executing document scripts.
- Follow generated links and bookmarks. Check metadata and extract associated files byte for byte. Validate each requested PDF/A and PDF/UA profile independently, including reading order and accessible structure. Validate embedded invoice data against the selected profile. Reject incompatible options explicitly.

## Read and change existing PDFs

- Test page ranges, reverse order, duplicates, per-input selections, fixed-size groups, bookmark splits and rotation. Verify destinations, page labels, links, outlines, layers, annotations, forms and attachment handling. Check loss warnings, name collisions and source protection.
- Compare plain text, spatial text, word and character boxes, Markdown and table cells against known answers. Test multi-column layouts, ruled and unruled tables, continuation markers, crop coordinates, nested images, repeated images and hidden layers.
- Search accented text, enforce an excerpt byte limit and follow the continuation. Identify text, mixed, scan and empty pages. Report OCR regions with reasons. Detecting the need for OCR does not OCR a document.
- List, validate, populate and flatten forms. Include checkboxes, radios, lists, custom fonts and a rejected field. Verify unchanged unrelated annotations and no partial output after rejection.
- Open with a supplied password, protect a new file with AES-256 and permissions, and check the result with a separate reader. Sign through a supported certificate provider and confirm the signed copy in an independent verifier. Warn before edits invalidate existing signatures. Check metadata removal separately.

## Deliver usable interfaces

- Verify local CLI installation, upgrades and removal on each [required test platform](60-testing.md#platform-checks). Run standard input and output, recursive folders, ordered parallel batches, JSON, JSON Lines and CSV. Include a damaged file between two valid inputs. Confirm warnings, exit status, resource limits and recovery.
- Run the same generation fixture through Blood, the CLI, JavaScript, Python, .NET and WebAssembly. Compare bytes with fixed metadata and a deterministic configuration. Check cold and reused engines and async requests. Test a browser, Node.js, Deno, Bun and an edge worker.
- Exercise the static browser-print interface, explicit asset resolvers, denied network access and per-job memory limits. Verify a clean job after a refused request. Keep hosted services optional.
- Publish benchmark measurements only with [reproduction evidence](70-benchmarks.md). Record unsupported targets or failed checks as open work.
