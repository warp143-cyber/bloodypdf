# Welcome to Tideway Studio

Fill a two-page employee onboarding form for Lina Tan, a new product designer. The studio, people and project are fictional. Use the supplied [form](onboarding.pdf) and [answers](values.json) to try the workflow without entering personal information.

## Make a staff copy

Use a build of BloodyPDF with the `forms` commands. Put the `bloodypdf` executable on your PATH. In a fresh writable copy of this folder, run the commands below in order. Each output needs a new filename.

```sh
bloodypdf forms inspect onboarding.pdf --json
bloodypdf forms validate onboarding.pdf --values values.json --json
bloodypdf forms fill onboarding.pdf --values values.json --out filled.pdf
bloodypdf forms flatten filled.pdf --out flat.pdf
bloodypdf forms label flat.pdf --header 'Employee onboarding' --footer 'Private copy' --numbers --out numbered.pdf
```

Inspection lists 12 fields. Validation should report `"valid":true`. Open `filled.pdf` to check the editable answers. Flattening turns the answers into page content. The final command adds the header, footer and page numbers.

## Check the result

The reference `numbered.pdf` measured **43,433 bytes**. Check both pages in a PDF viewer.

- Page 1 shows Lina Tan and a start date of 12 January 2027.
- Page 2 shows Studio tour and a checked confirmation box.
- Both pages show Employee onboarding at the top and Private copy at the bottom. The lower right corners show 1 and 2.

Run `bloodypdf forms inspect numbered.pdf --json` to confirm that the field list is empty. Keep `filled.pdf` for corrections. Earlier revisions remain recoverable in the flattened file, so never use this workflow for redaction.
