# Document Tools measurements

2 January 2027 (UTC+8) · BloodyPDF v0.4.0 source candidate · Blood 0.0.30

We timed four command-line jobs on synthetic PDFs. Each timing includes launching a fresh process, reading the input and writing a new file. Protecting and signing a PDF also start the optional Python provider. The timings exclude opening the desktop window, generating a test certificate and checking the output.

![Median protection and signing times by test machine](../assets/launch/v0.4.0/timings.svg)

## Time per job

Each cell shows the median and range in **milliseconds** for ten timed runs after one warmup. All 240 timed runs passed. The [individual attempts](../tests/benchmarks/stage4.csv) include 24 warmups and 24 separate memory runs, with input hashes and output sizes.

| Workload | Mac | Ubuntu | Windows | Pi 4 |
| --- | ---: | ---: | ---: | ---: |
| Number 100 pages · BloodyPDF | 46.6 (10.4–118.2) | 3.8 (2.7–4.9) | 38.4 (25.3–48.0) | 8.4 (7.9–9.1) |
| Number 100 pages · PyMuPDF | 2,108.7 (1,575.6–3,771.8) | 913.6 (878.1–1,236.4) | 3,563.6 (2,742.3–4,482.9) | 3,699.4 (3,687.1–3,711.7) |
| Number 1,000 pages · BloodyPDF | 63.1 (25.4–199.9) | 18.2 (17.4–21.1) | 61.3 (38.6–76.3) | 37.0 (36.1–39.0) |
| Number 1,000 pages · PyMuPDF | 7,940.0 (5,182.7–14,156.3) | 2,498.5 (1,788.7–2,902.8) | 5,400.5 (4,697.6–6,156.3) | 7,267.1 (7,239.0–7,278.8) |
| Protect 10 MB · BloodyPDF | 3,610.1 (2,472.4–4,335.6) | 592.2 (550.5–813.7) | 2,160.2 (1,706.0–2,588.3) | 2,473.8 (2,467.8–2,614.0) |
| Sign 100 pages · BloodyPDF | 5,471.3 (3,832.5–10,012.5) | 1,088.3 (1,062.9–1,691.0) | 4,433.1 (3,716.6–4,706.2) | 5,265.9 (5,241.5–5,284.4) |

For numbering, a [PyMuPDF 2.3 script](../tests/benchmarks/stage4.py) copies the same PDF and appends a number in the same font, size and position. The tools alternate which runs first. Each Python process imports the library again. A long-running application may spend less time on imports. Only numbering has a comparison tool.

On the Pi, protection and signing took longer than in the 31 December run, when the medians were 1.55 s and 3.72 s. Both the application build and the Python version changed, so the measurements cannot isolate the cause. The Mac was under heavy load during the new run.

The numbered pages contain a single short line each. Pages with more content can take longer. In an earlier Mac check on 200 content-heavy pages, labelling took 331 ms after changes and 58 ms before. We did not repeat that comparison in this run.

## Sampled resident memory

Each cell shows the largest resident set observed in MiB during one extra BloodyPDF run. The sampler sleeps 2 ms between observations and can miss short peaks or entire processes. For signing and protection the sampler includes the provider process and may count shared pages twice. These samples are unsuitable for setting memory limits.

| Workload | Mac | Ubuntu | Windows | Pi 4 |
| --- | ---: | ---: | ---: | ---: |
| Number 100 pages | No sample | 5.0 | 6.4 | 3.9 |
| Number 1,000 pages | 5.3 | 8.4 | 8.3 | 9.8 |
| Protect 10 MB | 114.6 | 80.1 | 75.9 | 83.3 |
| Sign 100 pages | 75.1 | 79.0 | 79.7 | 73.6 |

## Repeat the test

[Install the provider](12-document-tools.md#install-document-tools) and set both executable paths. Build the CLI with `blood build cli.main --release --offline`. The Linux and Windows builds used `BLOOD_CPU=generic`. The Windows cross-build used `--target windows-x64` and the Pi cross-build used `--target aarch64-unknown-linux-gnu`. Run these commands in the project root. If you downloaded the v0.4.0 source archive, replace `--revision "$(git rev-parse HEAD)"` with `--revision v0.4.0`.

```sh
"$BLOODYPDF_PYTHON" -m pip install pymupdf==2.3 psutil==7.2.2
"$BLOODYPDF_PYTHON" -B tests/benchmarks/stage4.py --revision "$(git rev-parse HEAD)" > measurements.json
```

The tests used pikepdf 10.20.1, pyHanko 0.38.2 and cryptography 51.0.1. The [driver](../tests/benchmarks/stage4.py) generates the inputs locally and checks that each command leaves its source unchanged. It extracts every page number, checks its position and compares the rendered corner of every page with a reference image. It compares the protected scan with the original after authentication. For the signed document it checks that the original bytes are intact and verifies the signed byte ranges, content digest and signature with a disposable certificate. It does not check trust over the network.

## Machines

- **Mac** · macOS 27.3, Apple M2, 8 logical CPUs, 24.0 GiB RAM, 61.6 GiB free, Python 3.13.13. The Mac ran on AC power. The starting one-minute load average was 73.24 on eight logical CPUs. Heavy background activity may have increased these times.
- **Ubuntu** · Ubuntu 26.04.1 x64, dual Xeon E5-2698 v3, 64 logical CPUs, 121.4 GiB RAM, 10,225.8 GiB free, Python 3.13.18. The starting one-minute load average was 0.00. The job ran at nice 10 with idle I/O priority and the schedutil governor.
- **Windows** · Windows 11 x64 VM, Xeon E5-2698 v3, 8 logical CPUs, 15.9 GiB RAM, 59.4 GiB free, Python 3.13.13. The guest used the Balanced power plan and Task Scheduler priority 4. A status query ran during one provider call.
- **Pi 4** · Ubuntu 26.04.1 ARM64, Raspberry Pi 4 Model B (Cortex-A72), 4 logical CPUs, 3.7 GiB RAM, 18.4 GiB free, Python 3.13.18. The starting one-minute load average was 0.04. The job ran at nice 15 with idle I/O priority and the ondemand governor.

The Windows guest and Ubuntu x64 host share a server. Compare tools on the same machine. The hosts differ in hardware, scheduling and background activity.
