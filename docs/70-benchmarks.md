# Benchmark procedure

These workloads measure development and future builds. The [first results](#development-results) come from a private build and have not been rerun independently. Run the [correctness checks](60-testing.md) before comparing timings.

For v0.4.0, [repeat the Document Tools measurements](72-document-tools.md) with generated inputs. For v0.3.0, [repeat the five-page CLI comparison](71-mixed-submission.md) with fictional inputs. It measures output bytes and checks page contents. The participant exercise below measures how people use a tool.

## First end-to-end comparison

Use fictional documents with visible page identifiers and a known small-print reference code. Give the participant three phone photos A, B and C and a five-page PDF. Ask them to submit one PDF containing A, page 2, B, page 5 and C in that order, with B rotated upright, within a 2 MB upload limit. Start with the files on disk and stop when the saved copy has been checked.

Record completion without help, elapsed time, incorrect pages, intermediate saves and whether the participant can read the code. Alternate the order of tools across participants. Record unsupported operations separately.

## Workloads

| ID | Case | Input and measurement boundary |
|---|---|---|
| BENCH-9007-01 | Startup | First launch after reboot to an interactive empty window |
| BENCH-2001-01 | Merge | 100 one-page text PDFs with distinct page IDs, command start to completed write |
| BENCH-1001-01 | Photos | 20 distinct 12 MP JPEGs, original resolution, command start to completed write |
| BENCH-2005-01 | Preview | Open a 200-page scan at fit-to-window until the first page is legible |
| BENCH-3001-02 | Mixed submission | Two JPEGs, one PNG and pages 2 and 5 of a statement, command start through final size decision at 2 MB |
| BENCH-3001-01 | Existing PDF compression | 20 MB image-heavy PDF to 2 MB, command start through final byte check |
| BENCH-9007-02 | Idle memory | Empty desktop window after 60 s, sum resident memory across app processes |
| BENCH-9007-03 | Install footprint | Fresh installed core files including required runtimes and excluding optional OCR packs |

Start with BENCH-3001-02 for stage 1. Record BENCH-3001-01 separately when optimization of images already inside PDFs is available. A result for newly added photos cannot establish that capability.

Freeze inputs before comparing tools. Record each fixture’s name, byte count, page count, dimensions and checksum. Use the same files for every revision. Also include a text-heavy PDF, a rotated HEIC, a transparent PNG, a WebP, an invalid file and a document already below the limit.

## Measurement protocol

Record the tested revision, release build flags, competitor version and edition, settings, OS, CPU, RAM, power mode and available disk space. Use the same machine on mains power. Close unrelated workloads. Keep fixtures on local storage. Record whether browser assets were cached and whether inputs were already loaded.

Run five independent cold starts. For other timings, warm up once and measure ten runs per case, alternating tool order. Report the median and range plus all failed attempts. Keep application startup separate from in-app operations. Compare CLI wall time with CLI wall time and human task time with human task time.

For size targets, test 500 KB, 1 MB, 2 MB, 5 MB and 10 MB. Include a size limit that cannot be met at the minimum allowed quality. Record actual bytes, readability and warnings. Exclude unsuccessful attempts from successful timing statistics and report their count separately.

## Reporting results

Submit the workload ID, date, revision, host, settings, fixture checksum, successful and total attempts, median, range, output size and quality observations. Attach raw measurements and reproduction steps. When publishing verified results here, link the evidence and identify any independent reruns.

## Development results

30 December 2026. Private development builds in release mode, with local files. Each command line case had one warmup and ten measured runs unless stated. No run failed, the inputs stayed unchanged and every system wrote the same bytes. Nobody outside the project has rerun these results.

| System | Hardware | Load during the runs |
|---|---|---|
| Ubuntu 26.04.1 | Xeon E5-2698 v3, 130 GB of memory, hard disks | Shared server |
| Ubuntu 24.04.5 | Xeon E5-2696 v4, 135 GB of memory, NVMe disk | Shared server |
| Windows 11 | Virtual machine with 8 processors and 17 GB of memory on the first server | Shared server |
| macOS 27.3 | Apple M2, 26 GB of memory | In use, at low priority |
| Ubuntu 26.04.1 ARM64 | Raspberry Pi 4 Model B, 4 GB of memory | Other services installed, at low priority |

### Command line

Each cell gives the median and the range from command start to completed write.

| ID | Case | Ubuntu 26.04 | Ubuntu 24.04 | Windows 11 | macOS 27.3 | Raspberry Pi 4 | Limit |
|---|---|---:|---:|---:|---:|---:|---:|
| BENCH-2001-01 | Merge 100 PDFs | 6.5 ms (6.0–8.0) | 6.9 ms (5.9–8.6) | 77.8 ms (64.9–111.0) | 8.7 ms (7.8–13.0) | 13.9 ms (12.8–15.0) | 3 s |
| BENCH-1001-01 | 20 photos of 12 MP | 1.85 s (1.81–2.87) | 2.80 s (2.30–3.15) | 3.33 s (3.22–3.49) | 0.67 s (0.63–0.70) | 4.05 s (4.00–4.17) | 5 s |
| BENCH-3001-02 | Mixed submission at 2 MB | 0.24 s (0.22–0.52) | 0.24 s (0.23–0.31) | 0.44 s (0.42–0.50) | 0.14 s (0.14–0.14) | 0.54 s (0.54–0.54) | 10 s |
| None yet | 100 one-page jobs in one batch, one worker | 22.5 ms (20.5–23.2) | 22.7 ms (16.8–23.9) | 321 ms (296–363) | 34.2 ms (30.5–35.4) | 45.2 ms (44.2–46.2) | 10 s |
| None yet | 100 one-page jobs in one batch, eight workers | 22.3 ms (21.4–23.1) | 21.0 ms (17.2–32.3) | 330 ms (277–373) | 33.6 ms (32.4–41.0) | 45.6 ms (45.0–46.8) | 10 s |
| None yet | Split 100 pages into 100 files | 8.9 ms (8.1–9.6) | 8.5 ms (7.4–9.3) | 158 ms (137–183) | 11.1 ms (10.8–24.1) | 16.6 ms (15.8–17.0) | 3 s |
| None yet | Fill a form with 100 fields | 4.3 ms (3.6–5.4) | 3.9 ms (3.3–4.8) | 57.0 ms (52.4–63.8) | 4.0 ms (3.8–4.4) | 8.8 ms (8.6–9.5) | 3 s |
| None yet | Read the text of a 20-page report | 95.3 ms (70.2–98.0) | 188 ms (162–235) | 245 ms (217–262) | 55.5 ms (54.4–58.2) | 171 ms (169–173) | 5 s |

The photo case on Ubuntu 26.04 had twelve runs.

### Desktop

| ID | System | Runs | Median | Range | Limit |
|---|---|---:|---:|---:|---:|
| BENCH-9007-01 | Ubuntu 26.04 desktop in a virtual machine, hard disks | 5 restarts | 0.56 s | 0.47–0.57 s | 1 s |
| BENCH-9007-01 | Ubuntu 26.04 desktop in a virtual machine, NVMe disk | 5 restarts | 0.38 s | 0.37–0.43 s | 1 s |
| BENCH-9007-01 | Windows 11 in a virtual machine, hard disks | 5 restarts | 0.90 s | 0.75–2.70 s | 1 s |
| BENCH-9007-01 | Windows 11 in a virtual machine, NVMe disk, new copy, with internet | 3 restarts | 0.66 s | 0.56–0.72 s | 1 s |
| BENCH-9007-01 | Windows 11 in a virtual machine, NVMe disk, new copy, without internet | 3 restarts | 0.71 s | 0.62–0.79 s | 1 s |
| BENCH-2005-01 | Ubuntu 26.04, after clicking Add | 12 | 0.67 s | 0.54–1.04 s | 1 s |
| BENCH-2005-01 | Windows 11 | 12 | 0.64 s | 0.60–0.80 s | 1 s |
| BENCH-2005-01 | macOS 27.3 | 12 | 0.55 s | 0.30–1.58 s | 1 s |

On a bare Ubuntu 26.04 server without a desktop, the first start read the system's own graphics files from a hard disk and took 1.63 s, with a range of 1.49–5.14 s. From memory it took 0.25 s.

One of the five starts on Windows with hard disks took 2.70 s while the disk was busy.

Microsoft Defender scans a new program file at its first use. In the Windows NVMe rows, every run used a copy that this Windows had never seen. The installer now starts the app once without a window and loads its PDF library, so these scans happen during the installation. All times below are medians of three copies, measured after a restart.

| Windows 11, new copy | Old installer | New installer |
|---|---:|---:|
| First start, with internet | 4.60 s | 0.66 s |
| First start, without internet | 13.26 s | 0.71 s |
| Pages of the first PDF, with internet | 2.76 s | 0.27 s |
| Pages of the first PDF, without internet | 2.17 s | 0.74 s |
| Installation, with internet | 6.60 s | 9.52 s |
| Installation, without internet | 15.40 s | 17.63 s |

Defender did not send samples to Microsoft in these runs, which is not its default. The installer also starts the command line program once, so its scan happens during the installation too. The ZIP packages have no installer. Their first use on Windows can still be slow.

Two of the twelve previews on macOS took over 1 s. An earlier series, run while other programs kept the Mac busy, had a median of 1.07 s.

| ID | Ubuntu 26.04 | Windows 11 | macOS 27.3 | Limit |
|---|---:|---:|---:|---:|
| BENCH-9007-02 | 41.5 MB | 16.9 MB | 92.8 MB | 100 MB |
| BENCH-9007-03 | 5.6 MB | 14.1 MB | 4.7 MB | 50 MB |

The Ubuntu size leaves out the shared graphics packages that a desktop already has. A bare server installs about 100 MB of them.

BENCH-3001-01 has no result, because the app cannot yet shrink images already inside a PDF.
