<img src="assets/bloodypdf.png" width="96" height="96" alt="">

# BloodyPDF

**A bloody good PDF toolkit.** Built with [Blood](https://github.com/anomalyco/blood) by [warp143](https://github.com/warp143-cyber).

Combine photos and selected PDF pages into one file that fits an upload limit. BloodyPDF works offline, keeps the originals intact and checks the size of the finished PDF.

**v0.3.1 · Source release.** [Build with Blood 0.0.28](docs/10-getting-started.md#build-from-source). You can build the CLI on its own. [Prebuilt downloads](ROADMAP.md#planned-downloads) are planned separately.

## Five pages under 2 MB

![Eight pages become five. Keep the plan and notes, move the portrait photo between them and save under 2 MB.](assets/launch/v0.3.0/five-pages.gif)

A handover portal accepts one PDF. Pick the courtyard plan and the notes from the [Rumah Sela report](examples/rumah-sela/handover.pdf) and add three site photos. The finished file measured **1,761,770 bytes**. Both report pages stayed searchable.

[Watch the 24-second Mac demo](assets/launch/v0.3.0/bloodypdf-v0.3.0.mp4) · [Follow the walkthrough](docs/11-five-page-upload.md) · [Run the example](examples/rumah-sela/README.md) · [Compare the photos](assets/launch/v0.3.0/saved.png) · [See the 1 KB refusal](assets/launch/v0.3.0/over-limit.png)

[Open the finished PDF](examples/rumah-sela/expected/upload.pdf) · [Download the complete sample ZIP](https://github.com/warp143-cyber/bloodypdf/releases/download/v0.3.0/Rumah-Sela-sample.zip)

## Prepare a file for upload

On the desktop, choose **Add files**, arrange the pages, set the limit and choose **Save a copy**. From the command line, [build the CLI](docs/10-getting-started.md#command-line-tool) and run these commands from the repository root on macOS or Linux.

```sh
cd examples/rumah-sela
../../bloodypdf prepare courtyard.jpg --pages 2 handover.pdf screen.jpg \
  --pages 5 handover.pdf lounge.jpg --target 2MB --output ../../upload.pdf --json
```

BloodyPDF adjusts the photos and measures the entire PDF. If it cannot fit, the CLI reports the smallest size it tried and leaves no new file. The sample uses a fictional project and AI-generated images.

## Choose an interface

- The [desktop app](docs/10-getting-started.md#on-the-desktop) lets you preview, rotate, crop and rearrange pages.
- The [command-line tool](docs/40-cli-reference.md) suits scripts.
- The separate [reader](docs/40-cli-reference.md#build-the-reader) extracts text, tables and images and searches PDFs.
- The [Blood library](docs/50-library-reference.md) adds the same document rules to [Blood](https://github.com/anomalyco/blood) applications.

## Release progress

| Version | Focus | Status |
|---|---|---|
| [v0.3.0](CHANGELOG.md#v030) | Prepare, arrange and read PDFs offline | Released |
| v0.4 | Fill forms, number pages and sign copies | In verification |
| v0.5 | Print HTML and CSS as PDF | In verification |
| v0.6 | Connect other apps and distribute prebuilt tools | Planned |

See the [roadmap through v1.0](ROADMAP.md#release-plan) for compression research, offline OCR and later milestones.

## Follow or contribute

Can you find `RS-05` on page 4 of the saved PDF? [Tell us what you see](CONTRIBUTING.md) with your operating system, size limit and output size. Please use fictional documents.

See the [changelog](CHANGELOG.md), [roadmap](ROADMAP.md), [feature catalogue](docs/20-features.md), [documentation index](docs/00-index.md) and [contribution guide](CONTRIBUTING.md). BloodyPDF uses the [MITNC-1.0 license](LICENSE).
