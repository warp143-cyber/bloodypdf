# Contributing to BloodyPDF

You can contribute a document workflow, a reproducible test or a correction to the guides. To try a change locally, [build from source](docs/10-getting-started.md#build-from-source) and check the [CLI](docs/40-cli-reference.md) or [library](docs/50-library-reference.md) reference. Please read the [project license](LICENSE) before contributing.

## Pick a task

1. Browse the [feature catalogue](docs/20-features.md). Search existing GitHub issues and pull requests for the feature ID.
2. Join the existing discussion or open an issue. Give a new idea a descriptive title and leave ID assignment to maintainers.
3. For a larger change, describe the approach and trade-offs before writing code. For a small documentation correction, a direct pull request is fine.

### Example issue

**[F-1003] Keep a portrait HEIC upright when importing it**

A generated portrait photo has a marker at its top edge and orientation metadata. Import it alongside a PDF page. The marker should appear at the top in both the preview and the saved copy. A second import should leave the source unchanged.

Include the operating system, relevant tool versions, steps and expected outcome. For an observed bug, include the actual result. Use synthetic files with invented names and data. Never attach personal documents, credentials or private metadata.

## Submit a change

- Fork the repository and open a focused pull request against main. Link the issue and feature ID when applicable.
- Explain what changed, how you checked it and what remains untested. Follow the [writing and ID conventions](docs/01-documentation-standards.md).
- For documentation, preview tables and follow every changed link. For implementation, include [tests](docs/60-testing.md). For speed claims, supply [reproducible measurements](docs/70-benchmarks.md).
- Address review comments and update the evidence when the change affects behavior. Maintainers review scope, correctness and documentation before merging.

Suggested issue labels include `good first issue`, `help wanted`, `feature`, `bug`, `documentation` and `performance`. Use them when available.
