# Can five pages fit a 2 MB upload?

**BENCH-3001-02 · BloodyPDF v0.3.0 · 31 December 2026**

BloodyPDF saved a **1,304,126-byte** copy in all ten measured attempts at 2 MB. At 500 KB, the smallest attempt was 714,855 bytes. The CLI returned exit code 2 and created no output file. The four input files kept their original checksums.

The task combines two JPEGs, a transparent PNG and two pages of a five-page statement. The order is **photo A → S2 → image B → S5 → photo C**. A simple PyMuPDF script assembled the same pages into 4,105,620 bytes. It preserved the original photo resolution and had no size target, retries or refusal logic. This baseline shows the size of one direct assembly. Other PyMuPDF programs can choose different compression settings.

## Repeat the run

[Build the CLI](10-getting-started.md#command-line-tool). The published measurements used v0.3.0 built with Blood 0.0.28. Run these commands from the repository root in a Python environment with Pillow and PyMuPDF. Choose a new output directory on local storage and allow at least 250 MB.

```sh
python3 -m pip install Pillow==13.0.0 PyMuPDF==2.1
python3 -B tests/benchmarks/mixed_submission.py ./bloodypdf mixed-results
```

The [runner](../tests/benchmarks/mixed_submission.py) generates [fictional inputs](../tests/fixtures/submission.py), prints their hashes and saves the PDFs and `mixed_submission.csv` in the new directory. Compare the hashes below before comparing results. A change in the image encoder or PDF library can change the input bytes.

To repeat just the main case after running the benchmark, use a fresh destination.

```sh
cd mixed-results
../bloodypdf prepare "photo A.jpg" --pages 2 statement.pdf B.png --pages 5 statement.pdf C.jpg --target 2MB --output check.pdf --json
```

Open the copy. The arrow on page 1 should point up. Select the text `S2` on page 2 and `S5` on page 4. Check for a blue corner and the code `R17` on page 3 and a green corner on page 5. Try the same command with `--target 1KB` and a new output name to see a refusal.

## Measured results

[Raw timings, exit codes and output SHA-256 hashes](../tests/benchmarks/mixed_submission.csv) include one warmup per case as trial 0. The rows below use trials 1 through 10. Limits use decimal bytes. All successful saves returned exit code 0 and an empty warnings list. Each output hash was stable across repetitions of its case.

| Case | Saved | Bytes on disk | Median ms | Range ms |
|---|---:|---:|---:|---:|
| 1 MB | 10/10 | 920,348 | 159.2 | 145.1–334.5 |
| 2 MB | 10/10 | 1,304,126 | 154.6 | 151.2–215.2 |
| 5 MB | 10/10 | 4,102,526 | 41.0 | 38.2–111.9 |
| 10 MB | 10/10 | 4,102,526 | 40.5 | 37.3–84.1 |
| PyMuPDF assembly | 10/10 | 4,105,620 | 163.2 | 141.1–681.2 |

| Limit | Refused with exit 2 | Smallest attempted bytes | Median ms to refusal | Range ms |
|---|---:|---:|---:|---:|
| 500 KB | 10/10 | 714,855 | 158.3 | 149.6–172.0 |
| 1 KB | 10/10 | 714,855 | 166.1 | 145.2–270.3 |

The runner checks the reported size against the actual file after each save and verifies that a missed limit leaves no file. It reopens each saved copy, checks the page count, extracts the two statement labels and samples the three image markers, the arrow, the transparent area over white and all 105 cells of the `R17` bitmap. The code remained legible in rendered samples. This test does not measure how well fine print survives on a real photograph or establish how much an existing PDF can shrink.

## Inputs

Each image represents one page. Dimensions are stored pixels for images and points for PDF pages. Photo A uses EXIF orientation 6 and displays at 1200 × 600.

| File | Dimensions | Bytes | SHA-256 |
|---|---|---:|---|
| `photo A.jpg` | 600 × 1200 | 936,026 | `648e4bbc333384573d3ae26d85330008dbfc990a8e0c7833b80a25b1e1b88f2f` |
| `statement.pdf` | 5 pages at 612 × 792 | 23,986 | `1ad1b8118606dc63c2d24ecd738d9b97527993b050749a2df72702314d4c325b` |
| `B.png` | 400 × 300 | 1,273 | `97f07fd1f3ed11a592906dbf4176f22218ba173f0afc765e5004daefae4f32b3` |
| `C.jpg` | 1600 × 1200 | 3,141,073 | `c8c2f35a437061c17e84e138c7182c3c94761de33392e415ffbc65b8fe245329` |

## How we measured

- **Build.** `blood build cli.main --release --offline -o bloodypdf` with default photo settings. Executable SHA-256 `a02779613a6a7ae4d62d696bdd7b654089b8e1c12c18ea7e53751d3856578d75`.
- **Environment.** macOS 27.3 build 26C62, Apple M2, eight CPU cores, 24 GiB RAM, AC power, low power mode off and 169 GiB free. Python 3.15.3, Pillow 13.0.0, PyMuPDF 2.1 and MuPDF 1.28.6.
- **Timing.** The runner reverses case order each round. A fresh process reads local files each time. Timing starts before process launch and ends at exit. This includes interpreter startup for the Python reference. Fixture creation, file verification and rendering take place outside the timed section. The filesystem cache stays warm.
- **Limits.** The host carried other workloads. Its one-minute load average ranged from 38.07 at the start to 33.13 at the end. Different startup costs and different work make these timings unsuitable for ranking the tools. This is one local run of the [mixed submission protocol](70-benchmarks.md#measurement-protocol). Independent reruns are welcome.
