# Feature catalogue

This is the authoritative list of feature IDs, priorities and status. For the scope of each version, see the [changelog](../CHANGELOG.md).

**P0** is the minimum for phase one. It includes the offline submission workflow, document generation, extraction, editing and developer interfaces. **P1** identifies candidates for later releases. **P2** records ideas for discussion. See the [roadmap](../ROADMAP.md) for the sequence.

To help, search issues for the ID, then [describe a use case or propose a test](../CONTRIBUTING.md). For example, a rotated phone photo makes a useful test for F-1003. See the [numbering rules](01-documentation-standards.md) before adding an entry.

Every P0 row needs a working demonstration before phase one is complete. Find the [stage for each P0 feature](61-phase-one.md#stage-assignments) and the examples needed to verify it. **Implemented** means the feature has working code and supporting test evidence. **In progress** means work has started and checks remain open. The 57 features assigned to stages 1–3 are implemented. Stage 4 adds nine more, bringing the total to 66. Stage 0 covers portability.

## Create documents

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-1001 | Import JPEG photos and respect their orientation. | P0 | Implemented |
| F-1002 | Import PNG images with transparency. | P0 | Implemented |
| F-1003 | Import HEIC photos and display rotated shots upright. | P0 | Implemented |
| F-1004 | Import WebP images. | P0 | Implemented |
| F-1005 | Combine photos and selected PDF pages in one document. | P0 | Implemented |
| F-1006 | Choose A4, A3, Letter or custom page dimensions. | P0 | Implemented |
| F-1007 | Set orientation automatically or choose it manually. | P0 | Implemented |
| F-1008 | Adjust margins and alignment. | P0 | Implemented |
| F-1009 | Fit the whole image, preview clipping with fill, keep original size or explicitly stretch. | P0 | Implemented |
| F-1010 | Create a blank document. | P1 | Proposed |
| F-1011 | Arrange multiple images on one sheet. | P0 | Implemented |
| F-1012 | Import Word documents. | P2 | Proposed |
| F-1013 | Import Excel workbooks. | P2 | Proposed |
| F-1014 | Import PowerPoint presentations. | P2 | Proposed |
| F-1015 | Import HTML. | P0 | Planned |
| F-1016 | Import Markdown. | P2 | Proposed |
| F-1017 | Lay out print styles, page breaks, named pages, repeating elements and counters. | P0 | Planned |
| F-1018 | Render styled blocks, inline content, lists, tables, columns, flexbox and grid. | P0 | Planned |
| F-1019 | Embed and subset fonts with selectable Unicode text, shaping and multilingual layout. | P0 | Planned |
| F-1020 | Render SVG, gradients, clipping, masks, layered backgrounds and other print effects. | P0 | Planned |
| F-1021 | Embed GIF first frames, AVIF, poster images and supplied assets with explicit diagnostics. | P0 | Planned |
| F-1022 | Generate links, internal destinations, heading bookmarks and document metadata. | P0 | Planned |
| F-1023 | Produce tagged documents and check PDF/UA-1 accessibility. | P0 | Planned |
| F-1024 | Produce PDF/A-2b, PDF/A-2u, PDF/A-3b and PDF/A-3u archival documents. | P0 | Planned |
| F-1025 | Embed associated files and structured invoice data for Factur-X and XRechnung. | P0 | Planned |
| F-1026 | Preview and export HTML and CSS locally in a browser studio with example templates. | P0 | Planned |

## Organize pages

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-2001 | Merge PDFs in the selected order. | P0 | Implemented |
| F-2002 | Split a PDF at chosen pages. | P0 | Implemented |
| F-2003 | Drag pages into a new order. | P0 | Implemented |
| F-2004 | Extract a page range in the requested order. | P0 | Implemented |
| F-2005 | Browse page thumbnails. | P0 | Implemented |
| F-2006 | Rotate individual pages. | P0 | Implemented |
| F-2007 | Crop a page and preview its visible area. Cropping can leave hidden content intact. | P0 | Implemented |
| F-2008 | Delete selected pages. | P0 | Implemented |
| F-2009 | Duplicate selected pages. | P0 | Implemented |
| F-2010 | Undo and redo changes to page order and appearance. | P0 | Implemented |
| F-2011 | Insert blank pages. | P1 | Proposed |
| F-2012 | Interleave front and back scans. | P1 | Proposed |
| F-2013 | Flag pages that look blank so you can check them before removing any. | P0 | Implemented |
| F-2014 | Flag possible duplicate pages for review. | P1 | Proposed |
| F-2015 | Split at bookmarks. | P0 | Implemented |
| F-2016 | Split into size-limited files only with permission. | P1 | Proposed |
| F-2017 | Retain navigation, annotations, fields, layers and relevant attachments across page operations. Report any losses. | P0 | Implemented |
| F-2018 | Zoom in on the page preview and move around the enlarged page. | P0 | Implemented |

## Compress and optimize

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-3001 | Target a limit in KB or MB and report when the result exceeds it. | P0 | Implemented |
| F-3002 | Optimize without losing image detail. | P0 | Implemented |
| F-3003 | Choose a compression preset and see whether it sacrifices detail. | P0 | Implemented |
| F-3004 | Adjust image resolution in DPI. | P0 | Implemented |
| F-3005 | Adjust image quality. | P0 | Implemented |
| F-3006 | Convert to grayscale by choice. | P0 | Implemented |
| F-3007 | Compare original, estimated and measured output sizes. | P0 | Implemented |
| F-3008 | Inspect the same area before and after compression. | P0 | Implemented |
| F-3009 | Show which pages contribute most to file size. | P1 | Proposed |
| F-3010 | Set compression options for a single page. | P1 | Proposed |
| F-3011 | Reuse duplicate embedded resources. | P0 | Implemented |
| F-3012 | Pass through eligible JPEG data, bound photo dimensions and preserve orientation during recompression. | P0 | Implemented |
| F-3013 | Control stream compression and generate repeatable output for fixed inputs and settings. | P0 | Implemented |

## Convert and extract

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-4001 | Export selected pages as JPEG images. | P0 | Implemented |
| F-4002 | Export selected pages as PNG images. | P0 | Implemented |
| F-4003 | Extract embedded images. | P0 | Implemented |
| F-4004 | Extract plain text. | P0 | Implemented |
| F-4005 | Export TIFF images. | P1 | Proposed |
| F-4006 | Export WebP images. | P1 | Proposed |
| F-4007 | Extract tables. | P0 | Implemented |
| F-4008 | Export Word documents. | P2 | Proposed |
| F-4009 | Export Excel workbooks. | P2 | Proposed |
| F-4010 | Export Markdown. | P0 | Implemented |
| F-4011 | Extract words and characters with page coordinates, region filters and layout controls. | P0 | Implemented |
| F-4012 | Search documents and return page-cited, byte-limited excerpts with a continuation. | P0 | Implemented |
| F-4013 | Identify text, mixed, scanned and empty pages and locate regions that need OCR. | P0 | Implemented |
| F-4014 | Read form values and annotations alongside visible page content. | P0 | Implemented |

## Edit and fill forms

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-5001 | Add text overlays. | P1 | Proposed |
| F-5002 | Insert images on a page. | P1 | Proposed |
| F-5003 | Draw freehand. | P1 | Proposed |
| F-5004 | Highlight content. | P1 | Proposed |
| F-5005 | Place a handwritten signature as a visual mark. | P1 | Proposed |
| F-5006 | Add watermarks. | P1 | Proposed |
| F-5007 | Add page numbers. | P0 | Implemented |
| F-5008 | Add headers and footers. | P0 | Implemented |
| F-5009 | Fill existing forms. | P0 | Implemented |
| F-5010 | Flatten filled forms into page content. | P0 | Implemented |
| F-5011 | Edit existing text. | P2 | Proposed |
| F-5012 | Permanently redact content, including recoverable copies. | P2 | Proposed |
| F-5013 | Design interactive forms. | P2 | Proposed |
| F-5014 | List form fields, choices, bounds and validation errors in machine-readable form. | P0 | Implemented |

## Scan and recognize text

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-6001 | Make scans searchable using OCR for English, Malay and Chinese. | P1 | Proposed |
| F-6002 | Detect document edges. | P1 | Proposed |
| F-6003 | Correct perspective in phone photos. | P1 | Proposed |
| F-6004 | Straighten tilted scans. | P1 | Proposed |
| F-6005 | Reduce shadows. | P1 | Proposed |
| F-6006 | Improve scan contrast. | P1 | Proposed |
| F-6007 | Detect the document language. | P2 | Proposed |
| F-6008 | Recognize handwriting. | P2 | Proposed |

## Document access and privacy

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-7001 | Password-protect a new copy. | P0 | Implemented |
| F-7002 | Open a protected document with a supplied password. | P0 | Implemented |
| F-7003 | Inspect document properties. | P0 | Implemented |
| F-7004 | Remove document metadata. | P0 | Implemented |
| F-7005 | Sign with a certificate. | P0 | Implemented |
| F-7006 | Verify digital signatures. | P2 | Proposed |
| F-7007 | Control access to external assets and cap memory and work for untrusted input. | P0 | Planned |

## Automation

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-8001 | Process multiple jobs in a batch. | P0 | Implemented |
| F-8002 | Save and reuse settings. | P0 | Implemented |
| F-8003 | Chain operations into a pipeline. | P1 | Proposed |
| F-8004 | Watch a folder for new inputs. | P2 | Proposed |
| F-8005 | Expose operations through a local REST API. | P2 | Proposed |
| F-8006 | Process standard streams, page expressions and folders with ordered, structured output and diagnostics. | P0 | Implemented |
| F-8007 | Offer a reusable WebAssembly engine and JavaScript and TypeScript interfaces for browsers, servers and edge workers. | P0 | Planned |
| F-8008 | Offer Python APIs for rendering, reading, editing and extracting documents. | P0 | Planned |
| F-8009 | Offer a .NET API for PDF generation. | P0 | Planned |
| F-8010 | Support familiar browser-print calls for static HTML, local assets and controlled resource loading. | P0 | Planned |

## Core engine and interfaces

| ID | User outcome | Priority | Status |
|---|---|---|---|
| F-9001 | Parse existing PDFs and identify unsupported inputs by name. | P0 | Implemented |
| F-9002 | Expose document operations through a reusable Blood library. | P0 | Implemented |
| F-9003 | Run the same operations and report errors through a CLI. | P0 | Implemented |
| F-9004 | Complete the core workflow offline without signing in. | P0 | Implemented |
| F-9005 | Save a separate copy and preserve originals on failure or cancellation. | P0 | Implemented |
| F-9006 | Preserve selectable text and vector graphics on imported pages. | P0 | Implemented |
| F-9007 | Arrange and preview documents in a desktop workspace. | P0 | Implemented |
| F-9008 | Provide verified installation, upgrade and removal paths for supported desktop and developer targets. | P0 | In progress |
| F-9009 | Report incomplete recovery and isolate failed documents so the next job can proceed. | P0 | Implemented |
