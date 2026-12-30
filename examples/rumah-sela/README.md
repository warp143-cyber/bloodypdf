# Rumah Sela handover

Make [this five-page upload](expected/upload.pdf) from three photos and two pages of a report. The upload limit is 2 MB (2,000,000 bytes). Rumah Sela is a fictional house in Penang. The architectural images are AI-generated.

## On the desktop

1. Choose **Add files** and add [courtyard.jpg](courtyard.jpg), [handover.pdf](handover.pdf), [screen.jpg](screen.jpg) and [lounge.jpg](lounge.jpg) one at a time, in that order.
2. Delete report pages **4, 3 and 1** in that order. Use the numbers printed on the report. The first photo shifts the sidebar positions by one.
3. Select the brick screen photo and choose **Move left** once.
4. Select the courtyard photo, enter `2 MB` and choose **Apply**. Compare the leaves and brick edges in both previews.
5. Choose **Save a copy** and give the file a new name outside this folder.

## From a terminal

[Build the CLI](../../docs/10-getting-started.md#command-line-tool) in the repository root. Start there and check that `sela-upload.pdf` and `sela-tiny.pdf` do not already exist. Both commands write to that folder. In Windows PowerShell, use `../../bloodypdf.exe` for the executable.

```sh
cd examples/rumah-sela
../../bloodypdf prepare courtyard.jpg --pages 2 handover.pdf screen.jpg --pages 5 handover.pdf lounge.jpg --target 2MB --output ../../sela-upload.pdf --json
```

Expect exit code 0 and `saved`. The reference copy measured **1,761,770 bytes**. BloodyPDF reports that it omitted document metadata.

From the same folder, try a 1 KB limit.

```sh
../../bloodypdf prepare courtyard.jpg --pages 2 handover.pdf screen.jpg --pages 5 handover.pdf lounge.jpg --target 1KB --output ../../sela-tiny.pdf --json
```

Expect exit code 2 and `limit_missed`. The smallest attempt measured **1,127,955 bytes**. No `sela-tiny.pdf` should appear. The originals and first copy should stay unchanged.

## Check your copy

Reopen it and compare the pages with [expected/upload.pdf](expected/upload.pdf).

1. Courtyard pool in daylight
2. Courtyard plan with searchable `RS-02`
3. Upright brick screen
4. Handover notes with searchable `RS-05` and the selectable date **25 November 2026**
5. Lounge at dusk

See the [illustrated walkthrough](../../docs/11-five-page-upload.md) for the Mac demo and CLI instructions.
