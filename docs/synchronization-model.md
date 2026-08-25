# Synchronization and Google Docs Version History

This document explains why `gdrive-md` distinguishes semantic Markdown comparison, exact comparison, rclone replacement, and Google Docs API patching.

## Two representations

A synchronized document has two representations:

* A local Markdown file.
* A native Google Doc that Google exports as Markdown on demand.

Google Docs normalizes Markdown during import and export. Common changes include:

* Trailing spaces used as Markdown hard line breaks.
* A trailing backslash rewritten as the equivalent two-space Markdown hard break.
* Escaped characters such as `\#` in link labels.
* Soft-wrapped bold labels joined to their following paragraph text.
* Escaped punctuation that does not change the rendered text.
* Table delimiter alignment and cell padding.
* Final blank lines.

These differences can make an exact line diff noisy even when the rendered content is equivalent.

## Semantic and exact comparison

The default comparison suppresses known Google Docs serialization differences:

```bash
gdrive-md diff project-notes
```

Use exact comparison to display the exported Markdown literally:

```bash
gdrive-md diff project-notes --exact
```

`--raw` is an alias for `--exact`.

The default `push` also uses semantic comparison. If only serialization formatting differs, it skips the upload rather than creating an unnecessary Google Docs revision.

## Aligning the local representation

When semantic content matches but exact Markdown differs, adopt Google's exported syntax locally:

```bash
gdrive-md align-local project-notes
```

The command refuses to proceed if meaningful content differs. Alignment provides a clean exact-diff baseline but does not change the behavior of a later rclone content upload.

## Why rclone replacement produces noisy history

Rclone updates a native Google Doc by uploading Markdown through the Google Drive API's import conversion. Google documents that updating a Docs, Sheets, or Slides file through conversion replaces its full contents. See [Upload file data](https://developers.google.com/workspace/drive/api/guides/manage-uploads).

Therefore, even when:

* local Markdown exactly matches a prior Google export;
* only one paragraph is added locally; and
* the Drive object ID remains unchanged;

Google Docs version history can mark every page as replaced.

This behavior was confirmed with a controlled document: an exact Google-exported baseline received one added paragraph through rclone, and Google Docs highlighted the entire document in version history.

## Granular Google Docs API updates

The Google Docs API exposes the document as indexed structural elements. Its [`documents.batchUpdate`](https://developers.google.com/workspace/docs/api/reference/rest/v1/documents/batchUpdate) method supports localized operations such as:

* `InsertTextRequest`
* `DeleteContentRangeRequest`
* `UpdateTextStyleRequest`
* `UpdateParagraphStyleRequest`
* `CreateParagraphBulletsRequest`
* `InsertTableRequest`

A proof of concept performed these steps:

1. Retrieve the document with `documents.get`.
2. Find a phrase inside a paragraph text run and obtain its start and end indexes.
3. Read the document's current revision ID.
4. Delete only that text range.
5. Insert replacement text at the same index.
6. Submit both requests atomically with `requiredRevisionId`.

Google Docs version history highlighted only the changed words. This confirms that Docs API patches preserve useful granular history.

## Revision safety

Patch requests should include:

```json
{
  "writeControl": {
    "requiredRevisionId": "revision-returned-by-documents.get"
  }
}
```

If a collaborator edits the document after it was read, the stale revision requirement causes the update to fail instead of silently overwriting the collaborator's work. The client must fetch the new document, recompute the patch, and ask the user to review it again.

## Structural patch flow

The history-preserving `patch` command uses this flow:

```text
Local Markdown
      │
      ▼
Temporary native Google Doc created through Drive import
      │
      ▼
Google Docs API structural representation
      │
      ├── compare with target document structure
      ▼
Localized, revision-locked batchUpdate requests
      │
      ▼
Target Google Doc with granular version history
```

Using a temporary converted document lets Google's importer interpret Markdown. The patch layer can then compare structured paragraphs, headings, lists, tables, links, and text styles instead of implementing a second Markdown renderer from scratch.

The patcher:

* Preserve unchanged target ranges.
* Generate operations only for added, removed, or modified structural elements.
* Apply operations from stable indexes or in controlled stages as indexes change.
* Reproduce formatting for inserted elements.
* Use revision locking.
* Refuse unsupported structures rather than silently replacing the full document.
* Remove temporary conversion documents after success or recoverable failure.

## Current command behavior

Currently available:

```bash
gdrive-md diff project-notes
gdrive-md diff project-notes --exact
gdrive-md align-local project-notes
gdrive-md pull project-notes
gdrive-md push project-notes
gdrive-md patch project-notes --dry-run
gdrive-md patch project-notes
```

The existing `push` remains an rclone full-document import. It:

* skips formatting-only changes;
* shows the meaningful diff;
* warns about full-document version history;
* asks for confirmation unless `--yes` is used.

The separate `patch` command is history-preserving for its supported structures. It uses one global
temporary conversion workspace configured with `gdrive-md workspace set`; the workspace is kept
outside individual pairs and can point to a personal `_tmp` folder. It never silently falls back to
rclone replacement. See the
[feature comparison and implementation tracker](feature-comparison.md) for the exact supported
surface and planned work.
