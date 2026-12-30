# Optional HEIC and WebP build

Use Blood 0.0.28 for this local build.

| Build | Built from | Photo formats | Native codecs |
|---|---|---|---|
| Default (lean) | The project | JPEG, PNG | None |
| Optional | A generated workspace | JPEG, PNG, HEIC, WebP | libheif, libwebp |

`workspace.py` copies the build sources to a new folder and replaces the default `photocodec` manifest with `full.blood`. It does not change the project, download, build or install anything.

## Prerequisites

The examples use these local tools and libraries.

- Blood 0.0.28, Python 3.10 or later, a C compiler and `pkg-config`
- the libraries normally needed to build the desktop app
- libheif 1.19 or later with an HEVC decoder plugin, and libwebp, including development headers
- PyMuPDF and Pillow with WebP support, for the tests

On Ubuntu 26.04 x64, install the [desktop build packages](../../docs/10-getting-started.md#desktop-app) and the optional decoders.

```sh
sudo apt install --no-install-recommends libheif-dev libheif-plugin-libde265 libwebp-dev
```

On macOS, `full.blood` looks for the libraries under `/opt/homebrew`. A libheif install can lack HEVC decoding, so its version alone does not prove HEIC works. The HEIC fixture tests do.

## Create a workspace

Run every block in the same Bash session, starting at the project root. All paths below are outside the project.

```bash
export ROOT="$PWD"
export WORK="$(mktemp -d)"
export WORKSPACE="$WORK/workspace" OUT="$WORK/out"
export BLOOD_DB="$WORK/blood-db"
mkdir -p "$BLOOD_DB" "$OUT/cli" "$OUT/desktop"
pkg-config --atleast-version=1.19 libheif && pkg-config --exists libwebp && echo "libraries found"
python3 -B "$ROOT/packaging/photocodec/workspace.py" --output "$WORKSPACE"
```

The workspace is a snapshot. After a source change, generate another at a new path. For a lean build, follow [Getting started](../../docs/10-getting-started.md#build-from-source) from the project root with a separate `BLOOD_DB`.

## Build the programs and test adapter

Use the same workspace for the CLI, native desktop, library consumer and scripted window. The Linux desktop build uses the Clang wrapper from the original project because the generated workspace contains only build sources.

```bash
(cd "$WORKSPACE" &&
  blood build cli.main --release -o "$OUT/cli/bloodypdf" &&
  (
    if [[ $(uname -s) == Linux ]]; then
      export BLOOD_CC="$ROOT/packaging/desktop/linux/clang-gtk.sh" BLOOD_DIRECT_LD=0
    fi
    blood build desktop.main --release -o "$OUT/desktop/bloodypdf"
  ) &&
  blood build photo_consumer.main --release -o "$OUT/photo_consumer" &&
  BLOODYPDF_OUT="$OUT" python3 -B tests/fixtures/build_desktop_replay.py)
export BLOODYPDF_CODEC_LIB="$OUT/photocodec-test.so"
cc -shared -fPIC -O2 "$WORKSPACE/libs/photocodec/heif.c" "$WORKSPACE/libs/photocodec/webp.c" \
  $(pkg-config --cflags --libs libheif libwebp) -lm -o "$BLOODYPDF_CODEC_LIB"
```

## Test

Set `BLOODYPDF_HEIC_FIXTURES` to the absolute path of the folder containing the rotated, tiled and grid HEIC files listed in `tests/integration/test_photo_codec.py`. Without those files, HEIC cases skip. Set `BLOODYPDF_OUT` separately to the default build output to exercise the lean WebP refusal.

```bash
export BLOODYPDF_CODEC_OUT="$OUT"
cd "$ROOT"
for suite in codec_workspace photo_codec optional_photos codec_limits webp_pixels
do
  python3 -B -m unittest discover -v -s tests/integration -p "test_${suite}.py" || break
done
```

Check the skip count. These suites exercise the C interface, compare PDF bytes from three callers, inspect saved pixels and test failure handling. Check the native desktop window separately.

## Limits

- Each image may have up to 40 million pixels. Inputs together must fit within 512 MiB both before and after normalization. Animated WebP is refused.
- The default optional workspace links to the developer machine’s libraries. Codec distribution, licensing and signing still need review.
- Windows needs compatible x64 headers, libraries and decoder plugins. The default Windows build uses the lean adapter.

## Package local test builds

Keep the default build for the standalone CLI archive. The optional builds below pair the CLI with the desktop. Use the same revision and codec configuration for both executables. Run from a clean source tree. Set `REVISION` to the 64-character lowercase SHA-256 of the approved source inventory, or to a verified public Git commit. The packages record this value. Keep private Git identifiers out of artifacts. Choose a new external directory for each trial. These commands produce private development artifacts. They do not establish permission to redistribute third-party code.

The standalone CLI and lean desktop packagers read the executable dependency tables before creating an output. They reject linked photo decoders. On macOS the lean binaries can use only system libraries. On Windows use the console executable for the CLI and put the specified PDFium runtime beside the GUI. Keep the Python readers in `packaging/cli/` alongside `archive.py` when staging a build.

### Ubuntu 26.04 x64

Build the optional programs above, then stage and inspect the Debian package. The packager checks that both executables link the expected HEIF and WebP libraries. Leave out `--with-codecs` when packaging the lean pair.

For both variants set `PDFIUM` to the path of the Linux x64 `libpdfium.so` from pypdfium2 5.15.2. Set `PDFIUM_SHA256` to the expected digest from a trusted build record. The library in the manylinux_2_17_x86_64 wheel has SHA-256 `c76dc0f7839644bfa7c3e3107a6068df714e339c861bb7d4519907b821d427f9`. Set `NOTICES` to a UTF-8 file containing the applicable third-party license texts and notices, including PDFium and its bundled components. Preserve the copyright symbols when converting older license files to UTF-8. The packager records both file hashes. Review the [distribution requirements](../../docs/31-dependencies.md) before sharing a build.

```bash
python3 -B packaging/desktop/linux/bundle.py --with-codecs \
  --pdfium "$PDFIUM" --pdfium-sha256 "$PDFIUM_SHA256" --notices "$NOTICES" \
  --binary "$OUT/desktop/bloodypdf" --cli "$OUT/cli/bloodypdf" \
  --revision "$REVISION" --output "$WORK/deb-root"
dpkg-deb --build --root-owner-group "$WORK/deb-root" "$WORK/desktop.deb"
dpkg-deb --field "$WORK/desktop.deb" Depends
```

Check for `libheif1` 1.21.2 or newer, `libwebp7` 1.5.0 or newer and `libheif-plugin-libde265`. The HEVC plugin is necessary even when libheif itself loads. On an isolated target, verify the installed app and CLI can decode a rotated HEIC and a WebP. A missing plugin should prevent package installation. A developer who extracts the binary directly may instead see a decode failure. Both variants use the same package name and replace each other.

### Apple silicon with a local decoder SDK

Use a separate Bash session. Set `SDK` to an absolute path outside the checkout. The tested SDK contains libheif 1.23.7 with libde265 1.1.3 built in as a decoder backend and plugin loading disabled, and the WebP decoder from libwebp 1.6.0. Its include folders are `include/libheif`, `include/libde265` and `include/webp`. Each library in `lib` has both a versioned name and its unversioned linker name. The latter can be a symbolic link inside that folder. The workspace generator copies regular files into the package.

```bash
set -eu
ROOT="$PWD"
WORK="$(mktemp -d)"
OUT="$WORK/out"
LIB="$SDK/lib"
mkdir -p "$OUT/cli" "$OUT/desktop"
python3 -B packaging/photocodec/workspace.py --mac-sdk "$SDK" --output "$WORK/src"
(
  cd "$WORK/src"
  BLOOD_DB="$WORK/test-store" BLOOD_CC="$ROOT/packaging/photocodec/test-clang.sh" \
    BLOODYPDF_TEST_LIBDIR="$LIB" BLOOD_NO_VERDICT_CACHE=1 blood test --all-reaching --offline
  export BLOOD_DB="$WORK/build-store"
  blood build cli.main --release --offline -o "$OUT/cli/bloodypdf"
  blood build desktop.main --release --offline -o "$OUT/desktop/bloodypdf"
)
python3 -B packaging/desktop/macos/dmg.py \
  --binary "$OUT/desktop/bloodypdf" --cli "$OUT/cli/bloodypdf" \
  --library "$LIB/libheif.1.dylib" --library "$LIB/libde265.0.dylib" \
  --library "$LIB/libwebpdecoder.3.dylib" \
  --revision "$REVISION" --output "$WORK/BloodyPDF.dmg"
hdiutil verify "$WORK/BloodyPDF.dmg"
```

Use the compiler wrapper only for the native test command. Its search path lets the Blood test process load libraries from the SDK. The app uses relocated copies under `Contents/Frameworks`. The minimum macOS version in the app comes from the highest requirement of all the included programs and libraries.

To include the decoder notices in this local image, add `--notices "$WORK/THIRD_PARTY_NOTICES.txt"` to the disk image command. Combine the notices from the exact versions of libheif, libde265 and libwebp in a regular UTF-8 text file. Review the contents separately. The packager checks the file format and the names libheif and libwebp. It embeds the original bytes under `Contents/Resources/THIRD_PARTY_NOTICES.txt` before signing. Verify the digest in the receipt after copying the app. A local image made without this option omits the decoder notices.

Mount the image read-only. Check the files against `receipt.json` beside the app. After copying the app out of the image, run `codesign --verify --deep --strict` on the copy. The executable changes during signing, so the embedded metadata records its earlier hash in `pre_bundle_signing_sha256`. The receipt records the final hashes. The local ad hoc signature does not identify a publisher. The disk image is unsigned.

### Windows x64

Use one pair built for `libheif.dll` with libde265 linked in and `libwebpdecoder.dll`. Supply PDFium, a UTF-8 file of combined notices for all four projects, and independently recorded SHA-256 values for each DLL. From Bash, set `BIN` to the directory containing the desktop executable, the DLLs, the combined notices and the `bin` folder for the CLI. Set `WORK` to a separate output directory.

```bash
python3 -B packaging/desktop/windows/photos.py \
  --binary "$BIN/BloodyPDF.exe" --cli "$BIN/bin/bloodypdf.exe" \
  --pdfium "$BIN/pdfium.dll" --pdfium-sha256 "$PDFIUM_SHA256" \
  --heif "$BIN/libheif.dll" --heif-sha256 "$HEIF_SHA256" \
  --webp "$BIN/libwebpdecoder.dll" --webp-sha256 "$WEBP_SHA256" \
  --notices "$BIN/THIRD_PARTY_NOTICES.txt" --revision "$REVISION" \
  --output "$WORK/BloodyPDF-photos.zip"
```

The packager checks the DLL roles, program imports, component names in the notices and expected hashes. Review the complete notices separately. Extract into a new folder. Verify each entry against `provenance.json`. Both programs need the two decoder DLLs beside them, and the desktop needs PDFium. Launch each from a separate working directory and confirm that the loaded DLL paths point inside the new folder. The lean installer accepts only its original file list. Use this optional ZIP directly.
