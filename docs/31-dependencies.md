# Build dependencies and redistribution

BloodyPDF v0.4.0 contains source code, build scripts, tests, project icons, sample documents and launch media. The [project license](../LICENSE) covers BloodyPDF. External components keep their own licenses. The source archive contains neither compiled programs nor third-party libraries.

## Choose what to install

| Component | Dependency | When you need it |
|---|---|---|
| CLI and Blood library | [Blood 0.0.30](https://github.com/anomalyco/blood/tree/v0.0.30) and its `image` and `pdf` packages | Run `blood pkg fetch` to get the versions in [package.lock](../package.lock). The CLI works independently of the desktop app and reader. |
| Reader | [PDFium](https://pdfium.googlesource.com/pdfium/+/main/LICENSE) | Supply the matching shared library as described in the [reader build guide](40-cli-reference.md#build-the-reader). |
| Windows desktop | Windows SDK and PDFium | Place `pdfium.dll` beside the executable. |
| macOS desktop | Apple frameworks including PDFKit | Build with the Xcode Command Line Tools. |
| Linux desktop | GTK 3, Cairo, GLib, JPEG and PDFium | Install the development packages for GTK 3, Cairo, GLib and JPEG. Use the same [PDFium build as the reader](40-cli-reference.md#build-the-reader). |
| Optional photo decoding | [libheif](https://github.com/strukturag/libheif), an HEIC decoder such as [libde265](https://github.com/strukturag/libde265) and [libwebp](https://chromium.googlesource.com/webm/libwebp/+/refs/heads/main/COPYING) | Follow the [optional photo build](../packaging/photocodec/README.md) for HEIC and WebP. |
| CLI security commands | Python 3.11 or later and [the local provider](../libs/protection/pyproject.toml) | Install for password protection, password checks, unencrypted export, document metadata removal and certificate signing. Other CLI commands run without Python. |
| Document Tools window | The CLI, the provider and [Tkinter](https://docs.python.org/3/library/tkinter.html) with Tcl/Tk | [Set up the window](12-document-tools.md#install-document-tools) with a Python installation that includes Tk support. The main desktop workspace can run separately. |
| Sample generation and tests | Python, [Pillow](https://pillow.readthedocs.io/en/stable/about.html#license), [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) (AGPL-3.0 or a commercial license) and [pypdfium2](https://pypi.org/project/pypdfium2/5.15.2/) | These tools generate or inspect fixtures. The independent signature test uses OpenSSL 3. The [document benchmark](../tests/benchmarks/stage4.py) also uses psutil. |

## Python provider

The provider pins [pikepdf 10.20.1](https://pypi.org/project/pikepdf/10.20.1/) (MPL-2.0) and [pyHanko 0.38.2](https://pypi.org/project/pyHanko/0.38.2/) (MIT). It uses pikepdf for PDF access, encryption and metadata changes. It uses pyHanko to sign and [cryptography](https://cryptography.io/en/latest/) 48.0.0 or later (Apache-2.0 or BSD-3-Clause) to check the signing credentials.

These licenses describe the named packages. If you distribute a Python environment, check the installed distributions and their bundled libraries separately. For example, pikepdf wheels can include qpdf and other native components. Review the license files and third-party notices in the wheels for each target, including the Python and Tcl/Tk runtimes if you ship them.

## Before distributing a build

- Review the [Blood license](https://github.com/anomalyco/blood/blob/c28f09053cb2fdabfd3bd6ee6aa8222ad3614309/LICENSE) and [third-party notices](https://github.com/anomalyco/blood/blob/c28f09053cb2fdabfd3bd6ee6aa8222ad3614309/THIRD-PARTY-NOTICES.md) at the locked revision. Include the applicable notices for the code in your build.
- The [Linux desktop packager](../packaging/photocodec/README.md#ubuntu-2604-x64) requires a verified PDFium library, its expected SHA-256 and the applicable third-party notices. The installed desktop loads `/usr/lib/bloodypdf-desktop/libpdfium.so`. The standalone CLI runs without PDFium.
- For PDFium and photo decoders, check the actual library build, bundled components, license texts and notices. HEIC builds can use different codec plugins. Review the terms that apply to the selected codecs and your distribution.
- Review the terms of any test tools you redistribute. The project does not ship their installers or Python packages.
