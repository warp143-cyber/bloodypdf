# Build dependencies and redistribution

BloodyPDF v0.3.1 contains source code, build scripts, tests and project icons. The [project license](../LICENSE) covers BloodyPDF. External components keep their own licenses. The source archive contains neither compiled programs nor third-party libraries.

## Choose what to install

| Component | Dependency | When you need it |
|---|---|---|
| CLI and Blood library | [Blood 0.0.28](https://github.com/anomalyco/blood/tree/v0.0.28) and its `image` and `pdf` packages | Run `blood pkg fetch` to get the versions in [package.lock](../package.lock). The CLI works independently of the desktop app and reader. |
| Reader | [PDFium](https://pdfium.googlesource.com/pdfium/+/main/LICENSE) | Supply the matching shared library as described in the [reader build guide](40-cli-reference.md#build-the-reader). |
| Windows desktop | Windows SDK and PDFium | Place `pdfium.dll` beside the executable. |
| macOS desktop | Apple frameworks including PDFKit | Build with the Xcode Command Line Tools. |
| Linux desktop | GTK 3, Cairo, GLib, JPEG and PDFium | Install the development packages for GTK 3, Cairo, GLib and JPEG. Use the same [PDFium build as the reader](40-cli-reference.md#build-the-reader). |
| Optional photo decoding | [libheif](https://github.com/strukturag/libheif), an HEIC decoder such as [libde265](https://github.com/strukturag/libde265) and [libwebp](https://chromium.googlesource.com/webm/libwebp/+/refs/heads/main/COPYING) | Follow the [optional photo build](../packaging/photocodec/README.md) for HEIC and WebP. |
| Sample generation and tests | Python, [Pillow](https://pillow.readthedocs.io/en/stable/about.html#license), [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) and [pypdfium2](https://pypi.org/project/pypdfium2/5.15.2/) | These tools generate or inspect fixtures. Running the compiled CLI does not require Python. |

## Before distributing a build

- Review the [Blood license](https://github.com/anomalyco/blood/blob/c3b7430d145ebedb7248e0b92a86780d14c8c211/LICENSE) and [third-party notices](https://github.com/anomalyco/blood/blob/c3b7430d145ebedb7248e0b92a86780d14c8c211/THIRD-PARTY-NOTICES.md) at the locked revision. Include the applicable notices for the code in your build.
- The [Linux desktop packager](../packaging/photocodec/README.md#ubuntu-2604-x64) requires a verified PDFium library, its expected SHA-256 and the applicable third-party notices. The installed desktop loads `/usr/lib/bloodypdf-desktop/libpdfium.so`. The standalone CLI runs without PDFium.
- For PDFium and photo decoders, check the actual library build, bundled components, license texts and notices. HEIC builds can use different codec plugins. Review the terms that apply to the selected codecs and your distribution.
- Review the terms of any test tools you redistribute. The project does not ship their installers or Python packages.
