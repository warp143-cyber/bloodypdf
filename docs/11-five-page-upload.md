# Five pages under 2 MB

The owner of Rumah Sela wants the courtyard plan, the handover notes and three site photos. The portal accepts one PDF up to 2 MB. We need to keep the fine lines on the plan and the text in the notes readable.

[Watch the 24-second Mac walkthrough](../assets/launch/v0.3.0/bloodypdf-v0.3.0.mp4) · [Download captions](../assets/launch/v0.3.0/bloodypdf-v0.3.0.srt) · [See the short animation](../assets/launch/v0.3.0/five-pages.gif)

The walkthrough uses Mac app captures with an animated pointer and highlights. The short animation shows the page order. Open the [five-page handover report](../examples/rumah-sela/handover.pdf) to follow along.

Rumah Sela is a fictional house in Penang. The architectural images are AI-generated. The report contains selectable text, a vector plan, a materials schedule and a site log.

## Assemble the upload on the desktop

Use the four files in [examples/rumah-sela](../examples/rumah-sela). Add each one separately to control the order.

1. Choose **Add files**. Add [courtyard.jpg](../examples/rumah-sela/courtyard.jpg), [handover.pdf](../examples/rumah-sela/handover.pdf), [screen.jpg](../examples/rumah-sela/screen.jpg) and [lounge.jpg](../examples/rumah-sela/lounge.jpg). You now have eight pages.
2. Delete **report** pages 4, 3 and 1 in that order. Look for the site log, materials schedule and cover. The courtyard photo comes first, so the report page numbers differ from the positions in the sidebar.
3. Select the portrait photo of the brick screen. Choose **Move left** once to place it between the plan and the notes.
4. Select the courtyard photo. Enter `2 MB` and choose **Apply**. Compare the brick edges and the leaves in the two previews.
5. Choose **Save a copy** and use a fresh filename. Reopen the saved PDF and check the order below.

![BloodyPDF comparing the courtyard before and after saving the five-page copy on macOS.](../assets/launch/v0.3.0/saved.png)

## Make the same file from a terminal

[Build the CLI](10-getting-started.md#command-line-tool) in the repository root. On macOS or Linux, start there and run the following commands. Each `--pages` applies to the next PDF only.

```sh
cd examples/rumah-sela
../../bloodypdf prepare courtyard.jpg --pages 2 handover.pdf screen.jpg \
  --pages 5 handover.pdf lounge.jpg --target 2MB --output ../../upload.pdf --json
```

The Mac app, the macOS CLI and the Ubuntu 26.04 x64 CLI produced identical five-page copies of **1,761,770 bytes**. The limit was 2,000,000 bytes. BloodyPDF adjusted the photos and reported that it omitted document metadata. The text on the imported pages stayed searchable. Other inputs can produce different sizes.

## Inspect the saved copy

[Open the reference PDF](../examples/rumah-sela/expected/upload.pdf) to compare it with your own result. The [sample instructions](../examples/rumah-sela/README.md) include both size checks.

Open `upload.pdf` from the repository root in a PDF reader. Search for both report IDs and zoom in on the plan.

| Page | What to check |
|---|---|
| 1 | A tree stands beside the courtyard pool in daylight. |
| 2 | Find `RS-02` on “The courtyard walk”. Check the numbered markers on the plan. |
| 3 | The brick screen is upright, with shadows on the walkway. |
| 4 | Find `RS-05` on “Handover notes”. Select the next visit date, 25 November 2026. |
| 5 | The lounge lights are on and the sky is dark blue. |

## Try a limit that cannot work

From the same sample directory, repeat the command with `--target 1KB` and a fresh destination such as `--output ../../tiny.pdf`. On the desktop, apply the new limit to the original arrangement and try saving another copy.

![Mac app reporting a smallest attempt of 1,127,955 bytes for a 1 KB limit.](../assets/launch/v0.3.0/over-limit.png)

The smallest attempt measured **1,127,955 bytes** against a limit of 1,000. The CLI returned `limit_missed` and exited with code 2. No new file appeared. The four inputs and the first copy stayed intact.

[Run the two automated checks](60-testing.md#rumah-sela-upload) or [report a problem](../CONTRIBUTING.md) with the page number, operating system and measured size. The [six-limit benchmark](71-mixed-submission.md) uses separate generated files with orientation markers.
