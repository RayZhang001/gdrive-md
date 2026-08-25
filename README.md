# gdrive-md

`gdrive-md` is a small command-line utility for synchronizing a local Markdown file with a native Google Doc through an existing [rclone](https://rclone.org/) Google Drive remote.

It supports a workflow in which collaborators edit a native Google Doc while a Markdown snapshot is maintained locally or in a source repository.

## Features

* Compare local Markdown with a live Google Doc without downloading a managed temporary file.
* Ignore formatting-only Markdown rewrites introduced by Google Docs, including table padding, escaped `#` characters, trailing whitespace, and final blank lines.
* Pull a Google Doc into a local Markdown file.
* Align a local file with Google Docs' exported Markdown formatting when meaningful content matches.
* Push Markdown into an existing native Google Doc without creating a second document.
* Require explicit permission before creating a missing remote document.
* Preview pushes with rclone's dry-run mode.
* List Drive objects and IDs.
* Produce a Google Docs editor URL without making the document public.
* Revoke link access previously created by `rclone link`.

The comparison normalizer is read-only. Pull and push operations transfer the original Markdown rather than rewriting it through the normalizer.

## Prerequisites

Install and configure:

* Python 3.10 or newer.
* [uv](https://docs.astral.sh/uv/).
* [rclone](https://rclone.org/).
* An rclone Google Drive remote with permission to access the target documents.

Confirm that rclone can see the configured remotes:

```bash
rclone listremotes
```

Native Google Docs are addressed through their exported Markdown name. For example, a Google Doc titled `project_notes` is normally addressed as:

```text
my-drive:Shared Folder/project_notes.md
```

## Installation

From this project directory, create the environment and install the CLI:

```bash
uv sync
```

Run it without activating the environment:

```bash
uv run gdrive-md --help
```

Optionally install it as a standalone user command managed by uv:

```bash
uv tool install --editable .
gdrive-md --help
```

## Diagnostic logging

The default log level is `WARNING`, which keeps routine command output concise. Set a lower level before the command name to inspect what the utility is doing:

```bash
gdrive-md --log-level INFO diff project-notes
gdrive-md --log-level DEBUG diff project-notes
```

The short option is also available:

```bash
gdrive-md -log debug diff project-notes
```

Log-level values are case-insensitive. The conventional `-l` alias is also supported.

`DEBUG` reports pair and configuration resolution, local and remote reads, byte counts, Markdown normalization, exact rclone commands, and the resulting diff status. It does not log document contents.

Supported levels are `DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL`. The value is case-insensitive. Set a default for the current shell with:

```bash
export GDRIVE_MD_LOG_LEVEL=DEBUG
gdrive-md diff project-notes
```

An editable installation uses the current source tree, so Python source changes are available immediately. After dependency or packaging changes, refresh it with:

```bash
uv tool install --force --refresh --editable .
```

## Initial checks

Check that rclone is available and display configured remotes:

```bash
uv run gdrive-md doctor
```

List a destination folder before selecting a document path:

```bash
uv run gdrive-md list 'my-drive:Shared Folder/Documentation'
```

The listing includes the path, Drive object ID, size, MIME type, and modification time. A native Google Doc is shown using its exported `.md` filename.

## Save frequently used pairs

Save a local Markdown file and Google Doc under a short name:

```bash
uv run gdrive-md pair add project-notes \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md'
```

The local path is stored as an absolute path. The remote path already contains the rclone profile
and target folder. The pair can then replace both paths in the synchronization commands:

```bash
uv run gdrive-md diff project-notes
uv run gdrive-md pull project-notes
uv run gdrive-md push project-notes --dry-run
uv run gdrive-md push project-notes
uv run gdrive-md url project-notes
```

Inspect or manage saved pairs:

```bash
uv run gdrive-md pair list
uv run gdrive-md pair show project-notes
uv run gdrive-md pair remove project-notes
```

Use `--replace` to update an existing pair:

```bash
uv run gdrive-md pair add project-notes \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --replace
```

Pairs are stored in a human-editable CSV file:

```text
~/.config/gdrive-md/pairs.csv
```

The file has three columns:

```csv
name,local,remote
project-notes,/absolute/path/docs/project_notes.md,my-drive:Shared Folder/Documentation/project_notes.md
```

CSV quoting is handled automatically when a path contains a comma. Set `GDRIVE_MD_CONFIG` to use a different registry file:

```bash
export GDRIVE_MD_CONFIG='/path/to/my-pairs.csv'
```

## Compare

Compare a local file with a Google Doc:

```bash
uv run gdrive-md diff \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md'
```

When a saved pair exists, the equivalent command is:

```bash
uv run gdrive-md diff project-notes
```

By default, the diff suppresses known Google Docs Markdown serialization noise. To see the exact exported Markdown differences instead:

```bash
uv run gdrive-md diff \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --exact
```

`--raw` is retained as an alias for `--exact`.

For scripts that need a nonzero status when differences exist:

```bash
uv run gdrive-md diff \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --exit-code
```

The command exits with status `0` by default after displaying differences. With `--exit-code`, it exits with status `1` when differences are found and status `2` for an operational error.

## Pull

Export the Google Doc and replace the local Markdown file:

```bash
uv run gdrive-md pull \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md'
```

## Align local Markdown formatting

When the default diff reports no meaningful differences but `diff --exact` shows Google Docs serialization changes, adopt the exported formatting locally:

```bash
uv run gdrive-md align-local project-notes
```

`align-local` proceeds only when normalized content is already equivalent. It refuses to overwrite the local file if any meaningful content differs. This provides a clean exact-diff baseline for subsequent local edits.

When the local file already differs, the command shows the meaningful diff and asks before overwriting it. Use `--yes` for a reviewed, non-interactive operation:

```bash
uv run gdrive-md pull \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --yes
```

## Push

Compare and then update an existing native Google Doc:

```bash
uv run gdrive-md push \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md'
```

Preview the rclone operation without changing Drive:

```bash
uv run gdrive-md push \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --dry-run
```

Skip the interactive confirmation after reviewing the diff:

```bash
uv run gdrive-md push \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --yes
```

By default, `push` skips the transfer when only Google Docs formatting artifacts differ. Use `diff --exact` to inspect those suppressed differences and `align-local` to adopt them locally.

### Google Docs version-history limitation

Google Drive's Markdown import operation replaces the full contents of an existing native Google Doc. Consequently, a meaningful `push` through rclone can appear in Google Docs version history as a whole-document replacement even though the CLI shows a small semantic diff. Matching whitespace or Markdown formatting cannot change this Drive API behavior.

The CLI warns before performing such an update. True granular Google Docs revision history requires a separate synchronization strategy based on the Google Docs API `documents.batchUpdate` method and structural Markdown-to-Google-Docs translation. The current rclone import-based `push` does not provide that behavior.

For history-sensitive documents, prefer editing in Google Docs and using `pull`. Use rclone-based `push` only when accepting the full-document revision behavior.

If the remote path does not exist, `push` stops instead of silently creating another document. To intentionally create a new native Google Doc:

```bash
uv run gdrive-md push \
  './docs/project_notes.md' \
  'my-drive:Shared Folder/Documentation/project_notes.md' \
  --create
```

## Obtain a private editor URL

Use the Drive object ID to construct an editor URL without changing sharing permissions:

```bash
uv run gdrive-md url \
  'my-drive:Shared Folder/Documentation/project_notes.md'
```

Do not use `rclone link` merely to obtain a URL. On Google Drive, that command creates link-based sharing and may make the document accessible to anyone with the link.

If public link access was previously created, revoke it with:

```bash
uv run gdrive-md revoke-public-link \
  'my-drive:Shared Folder/Documentation/project_notes.md'
```

## Recommended workflow

1. Run `diff` before editing locally or pulling.
2. If the Google Doc contains the authoritative changes, run `pull`.
3. Edit and review the local Markdown through the normal source-control workflow.
4. Run `diff` again immediately before publishing.
5. Run `push --dry-run` to preview the transfer.
6. Run `push` to update the existing Google Doc.
7. Run `diff` once more to confirm the meaningful content is synchronized.

Avoid simultaneous editing during a pull or push. The tool checks current content before prompting, but Google Drive does not provide an atomic compare-and-swap operation through this workflow.

## Development

Install development dependencies:

```bash
uv sync --all-groups
```

Run formatting and lint checks:

```bash
uv run ruff format .
uv run ruff check .
```

Build the package:

```bash
uv build
```
