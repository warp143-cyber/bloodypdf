# Getting started

BloodyPDF v0.4.0 comes as source code. Build the CLI to [complete an onboarding form](12-document-tools.md) or [assemble the Rumah Sela handover](11-five-page-upload.md) under 2 MB. The [submission exercise](#try-the-submission-exercise) below uses a separate set of generated test files.

## Build from source

Install [Blood 0.0.30](https://github.com/anomalyco/blood) and a C compiler for your system. From the repository root, run `blood pkg fetch` to get the dependencies pinned in `package.lock`. This needs a connection unless the dependencies are already cached. You can then build each program separately and work offline.

For Windows x64, follow [Blood's Windows setup guide](https://github.com/anomalyco/blood/blob/v0.0.30/docs/windows-bootstrap.md) for LLVM, Visual Studio Build Tools and the Windows SDK. Our [Windows 11 x64 checks](60-testing.md#platform-checks) used programs built on Linux. Building BloodyPDF on Windows itself remains unverified.

### Command-line tool

On macOS or Linux, build the CLI and check that it prints `bloodypdf 0.4.0`.

```sh
blood build cli.main --release --offline -o bloodypdf
./bloodypdf --version
```

On Windows, use `bloodypdf.exe` as the output name and run `.\bloodypdf.exe --version`. If you want to run `bloodypdf` from any folder, copy the executable into a directory on your `PATH`.

### Desktop app

| System | What you need |
|---|---|
| macOS on Apple silicon | Xcode Command Line Tools |
| Ubuntu 26.04 x64 | Install the packages below. Place [`libpdfium.so`](40-cli-reference.md#build-the-reader) beside the executable for previews and image export. |
| Windows x64 | Windows SDK and a copy of [`pdfium.dll`](40-cli-reference.md#build-the-reader) beside the executable for PDF previews |

On **Ubuntu 26.04 x64**, install the desktop build tools once. The [Clang wrapper](../packaging/desktop/linux/clang-gtk.sh) uses `pkg-config` to find the GTK, Cairo and JPEG headers. Only the desktop build needs this wrapper.

```sh
sudo apt install --no-install-recommends clang lld pkg-config libgtk-3-dev libcairo2-dev libglib2.0-dev libjpeg-dev
BLOOD_CC="$PWD/packaging/desktop/linux/clang-gtk.sh" BLOOD_DIRECT_LD=0 \
  blood build desktop.main --release --offline -o bloodypdf-desktop
./bloodypdf-desktop
```

On **macOS**, run these commands from the repository root.

```sh
blood build desktop.main --release --offline -o bloodypdf-desktop
./bloodypdf-desktop
```

On **Windows**, run `blood build desktop.main --release --offline -o bloodypdf-desktop.exe` and launch it with `.\bloodypdf-desktop.exe`. The default app and CLI accept JPEG, PNG and PDF inputs. To add HEIC and WebP, follow the [optional photo build](../packaging/photocodec/README.md).

### Document Tools

The CLI handles forms, headers, footers and page numbers on its own. To work in a separate window or run the CLI’s security commands, [install the optional Python package](12-document-tools.md#install-document-tools). You can open the window from the desktop app or run it directly with the CLI installed.

### Reader and library

The [reader](40-cli-reference.md#build-the-reader) needs PDFium on every platform. For page assembly and photo optimization in a Blood application, see the [library example](50-library-reference.md#build-the-example).

## Try the submission exercise

Imagine a portal that accepts one PDF up to 2 MB. You need three photos plus pages 2 and 5 of a five-page statement.

Use files named `photo A.jpg`, `B.png`, `C.jpg` and `statement.pdf`.

**Optional sample files.** The [sample generator](../tests/fixtures/submission.py) uses Python 3, PyMuPDF and Pillow. The generator uses these packages only to make sample files. With them installed, run the following commands at the repository root. Use a new, empty directory. The generator also creates files for error tests, which you can ignore.

```sh
mkdir sample
python3 tests/fixtures/submission.py sample
```

### From the command line

Run this in the folder that holds your files. If you generated the examples, run `cd sample` first. If the program is still in the repository root, replace `bloodypdf` with `../bloodypdf` on macOS or Linux, or `..\bloodypdf.exe` on Windows.

```text
bloodypdf prepare "photo A.jpg" --pages 2 statement.pdf B.png --pages 5 statement.pdf C.jpg --target 2MB --output "upload copy.pdf" --json
```

`--pages` applies only to the next PDF, so the statement appears twice. Pick an output name that is unused and differs from every input.

If the document cannot fit, the command reports the smallest size it tried and creates no file. Exit code 0 means the copy was saved. Open it and check for photo A, page 2, photo B, page 5 and photo C. Read the smallest detail you need.

To see a miss, use ordinary camera photos, change the target to `1KB` and the output to `"too small.pdf"`. Expect exit code 2, a `limit_missed` result and no `too small.pdf`. The [CLI reference](40-cli-reference.md) explains each result.

### On the desktop

1. Choose **Add files** and add photo A, the statement, photo B and photo C one at a time in that order.
2. Delete statement pages 4, 3 and 1.
3. Move photo B before statement page 5.
4. Set the limit to 2 MB and apply it.
5. If the result fits, choose **Save a copy** with a new name, then reopen the copy and check the order.

To change one page, select it and choose **Rotate left**, **Rotate right** or **Crop**. Crop asks how much to hide at each edge, in whole points. 72 points make one inch. The hidden part stays in the saved file, so do not use Crop to remove private content. **Show whole page** in the same dialog brings the page back, and **Undo** reverses each step. On a Mac, the small page pictures in the sidebar stay upright after a turn. The large preview and the saved copy do turn.

To read small print, zoom the preview with **−**, **+** and **Fit** next to the page strip, or press Ctrl and plus, Ctrl and minus, or Ctrl and 0. Hold Ctrl and turn the mouse wheel to zoom around the pointer. The steps go from 25 to 400 percent. Move a large page with the wheel, the scroll bars or by dragging. With the keyboard, press Tab until the preview or its scroll bar is selected, then use the arrow keys, Page Up and Page Down. Before and After always show the same part of the page. On a Mac, use **Zoom In**, **Zoom Out** and **Fit Page** in the View menu, or pinch. Zoom never changes the saved copy.

The crop in **Photo settings** applies to all photos, including any you add later. If you see `invalid_crop` when adding a smaller photo, clear or reduce the crop and add the photo again.

## Remove a local build

Close the programs and delete the executables you built or copied, including any copies on your `PATH`. Remove the local PDFium library only if no other program uses it. If you created a dedicated virtual environment for Document Tools, you can remove it after closing the window. Keep your inputs, saved documents and any credentials you need to reopen them.

## Suggest a change

Compare your needs with [the planned features](20-features.md). If something is missing, [propose a case through an issue](../CONTRIBUTING.md). Use invented examples and keep personal documents off GitHub.
