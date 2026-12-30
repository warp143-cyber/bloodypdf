# Documentation standards

Use these conventions for contributions written by people or with assistance from coding tools. Check facts and examples before submitting them.

## File names

Keep README.md, ROADMAP.md, CHANGELOG.md, CONTRIBUTING.md and LICENSE at the repository root. Within a documentation directory, use two digits and a short lowercase name separated by hyphens. Start at 00 for the index and 01 for standards. Leave gaps for related pages. Update the index and relative links with every move.

Public sections start at 10 for getting started, 20 for features, 30 for architecture, 40 for CLI, 50 for library, 60 for tests and 70 for benchmarks. Use ordinary Markdown links that resolve on GitHub. Label proposed behavior explicitly.

## Permanent identifiers

| Format | Meaning | Example |
|---|---|---|
| F-NNNN | Feature in the [catalogue](20-features.md) | F-3001 |
| REQ-NNNN-NN | Observable requirement | REQ-3001-01 |
| TEST-NNNN-NN | Test case | TEST-3001-01 |
| BENCH-NNNN-NN | Measured workload | BENCH-3001-01 |
| RFC-NNN | Proposal open for discussion | RFC-001 |
| ADR-NNN | Recorded architecture decision | ADR-001 |

The first feature digit denotes its original category. Use 1 for creation, 2 for organization, 3 for optimization, 4 for conversion, 5 for editing, 6 for scans, 7 for access, 8 for automation and 9 for the core and interfaces.

For a new idea, open an issue with a descriptive title. A maintainer checks for duplicates and assigns the next unused three-digit suffix in the category when adding the catalogue row. Recheck before merging concurrent additions. Keep the ID when names, priorities or categories change. Mark retired entries and link replacements. Never reuse an ID.

Requirements, tests and benchmarks repeat the feature digits and count independently from 01. Cite the requirement explicitly in each test. RFCs and ADRs each have their own sequence starting at 001. Link a decision to its proposal and affected features.

## Status and releases

Use Proposed for discussion, Planned for agreed scope, In progress for active implementation, Implemented for merged work with evidence, Released for a published version and Retired for a withdrawn entry. Update the catalogue in the same change as the supporting evidence. Link the relevant issue, pull request or release when available.

Use version tags of the form vMAJOR.MINOR.PATCH. During initial development use 0.x.y and document compatibility changes. From 1.0.0, raise the major number for incompatible public API changes, minor for compatible additions and patch for compatible fixes. Keep release notes in the [changelog](../CHANGELOG.md).
