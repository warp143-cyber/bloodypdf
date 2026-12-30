# Desktop shortcut regressions

Run from the repository root. These fixtures dispatch events to native controls in one process. They use synthetic documents or page counts. Each returns a nonzero exit status on a failed assertion. Also test the installed application with a real chooser. A fixture cannot verify operating system focus transfer or key repeat timing.

## macOS

Install the Xcode command line tools. The test builds the Objective-C fixtures in a temporary directory. It exercises menu and key dispatch, Command shortcuts during a pending save, and the PDFKit thumbnail edit callback.

```sh
python3 -B -m unittest discover -s tests/integration -p test_macos_thumbnail.py -v
```

Look for eight tests with no skips. The shortcut fixture makes 68 checks. The thumbnail harness delivers PDFKit edit notifications directly, so pointer drag recognition needs a separate check.

Run `test_mac_page_edits.py` the same way for Rotate left, Rotate right and Crop. Look for nine tests with no skips. It assumes a US keyboard layout.

## Linux

Use a development host with a C compiler, GTK 3 headers, pkg-config, Xvfb and xauth. Set `BLOODYPDF_LINUX_PDFIUM` to the full path of the application's `libpdfium.so`. The Python tests can also use the library from `pypdfium2_raw` when the variable is unset. Run the test on a separate display. The program creates GTK windows and may take focus there.

```sh
set -eu
out="$(mktemp -d)"
cp "$BLOODYPDF_LINUX_PDFIUM" "$out/libpdfium.so"
cc -Wall -Wextra tests/fixtures/linux_shortcut.c apps/desktop/linux_pdfium.c \
  $(pkg-config --cflags --libs gtk+-3.0) -lm -ldl -o "$out/linux_shortcut"
GDK_BACKEND=x11 GSETTINGS_BACKEND=memory NO_AT_BRIDGE=1 \
  timeout 35s xvfb-run -a -s '-screen 0 1440x960x24 -nolisten tcp' "$out/linux_shortcut"
```

Expect 116 checks. The harness consumes page events between presses. It verifies repeated Delete in the page strip and in an editable field, followed by a key release inside Photo settings. Holding Return should open Export page and leave the format menu waiting for another press. Escape must still cancel a pending write if a format menu has keyboard focus. Page edits attempted during a write must leave the original selection intact. A slow preview must wait until the write finishes. Commands queued at the end of an import must leave the result visible and the file dialogs closed.

Build and run `linux_page_edits.c` the same way and expect 274 checks. It covers the page turn and crop buttons, their shortcuts and the Crop page dialog. This command builds and runs it:

```sh
python3 -B -m unittest discover -s tests/integration -p test_linux_page_edits.py -v
```

Without `xvfb-run`, set `BLOODYPDF_TEST_DISPLAY` to a private X display.

`linux_zoom.c` checks the preview zoom. It sends real keys, wheel turns and drags to its display, and measures the page in the drawn window. It takes about three minutes. Expect 1,551 checks and no failures at 1440x960. Other screen and text sizes have slightly fewer checks. Its first comment lists the screen sizes to repeat it on. This command builds and runs it once:

```sh
python3 -B -m unittest discover -s tests/integration -p test_linux_zoom.py -v
```

Build `tests/fixtures/linux_start.c` with the first command. It checks that opening the window loads no 3D graphics driver. Use a fresh display for each run, because GTK stores its choice there. Expect four checks and exit status 0. Exit status 2 means that this display cannot load a driver, so the check proves nothing.

Build `tests/fixtures/linux_titlebar.c` with the first command. It checks the title bar that GTK draws on Wayland, in light and dark mode. Its first comment has the run commands. Expect no failed checks and exit status 0.

## Windows x64

In a MinGW UCRT shell, use a compiler targeting x86_64 Windows. The fixture includes the workspace implementation. Link the renderer separately.

```sh
set -eu
out="$(mktemp -d)"
cc -std=c11 -O2 -Wall -Wextra -D_WIN32_WINNT=0x0A00 -DWINVER=0x0A00 \
  tests/fixtures/windows_shortcut.c apps/desktop/windows_render.c \
  -Wl,--subsystem,console -Wl,--stack,8388608 -o "$out/windows_shortcut.exe" \
  -luser32 -lgdi32 -lole32 -lcomdlg32 -lshell32 -lwindowscodecs -luuid -lkernel32
"$out/windows_shortcut.exe"
```

Expect 50 checks. The hidden window handles the real message sequence for Delete on the page strip, Delete and Enter on the Delete button, text deletion and Ctrl+A in the limit field.

Build `tests/fixtures/windows_page_edits.c` with the same command. It checks Rotate left, Rotate right and Crop, including held keys, the text sent by the crop dialog, refusal without a page or during a save, and the layout of the smallest window at 100 to 200 percent. The crop dialog appears briefly, so run it in a signed-in desktop session. Expect exit status 0. A line starting with SKIP means that the screen was too small for that scale.

Build `tests/fixtures/windows_zoom.c` with the same command and add `-loleacc -loleaut32`. Copy the `pdfium.dll` of the application beside the program. It checks the zoom and position of the preview at 100, 150 and 200 percent display scale, with synthetic pages whose colours show which part is visible. Run it in a signed-in desktop session on a screen of at least 1920x1080. The window appears briefly near the end. It takes about two and a half minutes. Expect 4780 checks and exit status 0. This command builds and runs it when `BLOODYPDF_WINDOWS_PDFIUM` names that `pdfium.dll`:

```sh
python3 -B -m unittest discover -s tests/integration -p test_windows_zoom.py -v
```

## Check the installed application

Use an empty disposable folder and a synthetic multipage file.

1. Hold the page deletion shortcut. One page should disappear. Release the key and press it again to remove a second page.
2. Focus Save a copy. Hold the shortcut through cancellation, then release it. The picker should stay closed until the next press. Repeat after a successful save and check that only one copy exists.
3. While editing the size limit, keep deleting characters. Check that the document still has the same pages.
4. On a Mac, undo typed text while holding Command-Z. Repeats must leave the page order intact. In Photo settings, confirm that Undo affects the active editor and Cancel leaves the underlying size limit unchanged.
5. Rotate a page, crop it and undo both. Then repeat the edits, save a copy and check the page size in another viewer. The shortcuts are Ctrl+L, Ctrl+R and Ctrl+Shift+C on Windows and Linux, and Command-L, Command-R and Shift-Command-C on a Mac.
