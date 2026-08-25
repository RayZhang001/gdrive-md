# Feature Comparison and Implementation Tracker

This document keeps `gdrive-md` development tied to the intended workflow and records where
existing projects already provide useful implementations. A feature marked **Planned** is not a
promise of immediate implementation; priority is based on safety and the changelog workflow.

## Project comparison

| Capability | `gdrive-md` | [`md-gdoc`](https://github.com/MattFisher/md-gdoc) | [`gravitas-md2gdocs`](https://github.com/Significant-Gravitas/gravitas-md2gdocs) | [ExtraSuite](https://github.com/think41/extrasuite) |
| --- | --- | --- | --- | --- |
| Existing Google Doc updates | Yes | Yes | Range-based helpers | Yes |
| Granular Docs API history | Yes, structural `patch` | Yes, block diff | Request generation only | Yes |
| Authentication | Reuses rclone token | Separate OAuth files | Caller supplied | Reuses supported Google CLIs or gateway |
| Document association | CSV local/remote pairs | Markdown frontmatter | Caller supplied ID | Pulled workspace |
| Modifies Markdown with tool metadata | No | Yes | No | Uses a workspace layout |
| Markdown rendering | Temporary Google import | Custom compiler | Custom compiler | Custom reconciliation model |
| Revision-locked writes | Yes | No | Caller controlled | To be evaluated |
| Post-write structural verification | Yes | Export/snapshot update | No | To be evaluated |
| Remote-change snapshots | Not yet | Yes | No | Yes |
| Comments | Not yet | Pull and orphan warning | No | Yes |
| Tables | Yes, including table-cell changes | Yes, with diff-path restrictions | Not listed as supported | Yes |
| Nested lists | Not yet | Yes | Basic lists | Yes |
| Code blocks and block quotes | Not yet structurally verified | Yes | Yes | Yes |
| Multi-tab Google Docs | Not yet | Yes | No | Yes |
| Shared Drive paths | Through rclone | By document ID | Caller controlled | Yes |

External projects are references, not runtime dependencies. If code is adapted, record its source
repository, exact commit, license, and local modifications. Do not import an explicitly unstable
private module API without pinning and an ownership decision.

## `gdrive-md` implementation tracker

| Feature | Status | Priority | Notes |
| --- | --- | --- | --- |
| CSV pair registry | Implemented | Core | Keeps repository Markdown free of binding metadata. |
| Semantic and exact diff | Implemented | Core | Suppresses known Google export-only formatting noise by default. |
| Pull and formatting alignment | Implemented | Core | Supports Google-Doc-first editing. |
| Rclone full replacement push | Implemented | Fallback | Warns that Google history may show a whole-document replacement. |
| Structural patch dry run | Implemented | Core | Displays changed block ranges without touching the target. |
| Pre-patch content review | Implemented | Safety | Displays the semantic remote-to-local diff before temporary conversion or writes. |
| Paragraphs and headings | Implemented | Core | Uses styles produced by Google's Markdown import. |
| Inline text styles and links | Implemented | Core | Copies supported text runs and clears inherited styles. |
| Top-level bullet and numbered lists | Implemented | Core | Nested levels are refused. |
| Tables and table-cell changes | Implemented | Core | Supports regular tables with one paragraph per unmerged cell. |
| Multiple independent change regions | Implemented | Core | Regions are applied in reverse document order. |
| Deletion-only block regions | Implemented | Core | Final required Google Docs paragraph remains protected. |
| UTF-16 index calculation | Implemented | Safety | Required for Google Docs positions containing non-BMP Unicode. |
| Revision-locked writes | Implemented | Safety | Rejects a write if the document changes after it was read. |
| Post-write structural verification | Implemented | Safety | Refuses to report success when structural differences remain. |
| Global temporary workspace | Implemented | Safety | Keeps scratch Docs outside pair configuration and moves them to trash after use. |
| Snapshot-based pre-existing remote edit detection | Planned | High | Adapt the three-way state model used by `md-gdoc`; revision locking alone does not detect edits made before patch planning. |
| Automated request-builder tests | Planned | High | Add before broadening supported structures. |
| Append-only final-block changes | Planned | Medium | Currently refused when no stable target block anchors the insertion. |
| Comment orphan warnings | Planned | Medium | Candidate for adaptation from `md-gdoc`. |
| Nested lists | Planned | Medium | Requires grouped bullet creation and nesting-aware indexes. |
| Code blocks and block quotes | Planned | Medium | Must verify Google-import structure and round-trip behavior. |
| Multi-tab Docs | Planned | Low | Not required by the current changelog workflow. |
| Images, equations, and embedded objects | Not planned | Low | Refuse rather than silently replace or lose content. |

## Current structural patch guarantees

`gdrive-md patch`:

* uses the globally configured temporary conversion workspace;
* displays the meaningful remote-to-local content diff before creating the temporary document;
* compares the temporary Google-rendered source with the current target structure;
* applies only planned changed regions through the Google Docs API;
* locks every write to the revision that was just read;
* verifies the final structure against the rendered source;
* never falls back silently to rclone full-document replacement; and
* moves temporary conversion documents to Drive trash unless troubleshooting retention was
  explicitly requested.

Until snapshot-based conflict detection is implemented, review `gdrive-md diff` immediately before
patching. Revision locking protects edits made during the patch operation, but an older local file
can still intentionally replace remote changes that were already present when planning began.
