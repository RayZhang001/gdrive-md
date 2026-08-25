"""Typer command-line interface for Markdown and Google Docs synchronization."""

from __future__ import annotations

import logging
import time
import uuid
from enum import Enum
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.text import Text

from gdrive_md import __version__, config, rclone
from gdrive_md.docs_patch import PatchError, StructuralPatcher, build_plan
from gdrive_md.google_api import DocsClient, GoogleApiError
from gdrive_md.markdown import markdown_diff

app = typer.Typer(
    name="gdrive-md",
    help="Synchronize local Markdown files with native Google Docs through rclone.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
console = Console()
error_console = Console(stderr=True)
pair_app = typer.Typer(help="Manage frequently used local/remote path pairs.")
app.add_typer(pair_app, name="pair")
workspace_app = typer.Typer(help="Manage the global temporary conversion workspace.")
app.add_typer(workspace_app, name="workspace")
logger = logging.getLogger(__name__)


class LogLevel(str, Enum):
    """Supported CLI logging levels."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


Target = Annotated[
    str,
    typer.Argument(help="A saved pair name, or a local Markdown path when REMOTE_PATH is given."),
]
OptionalRemotePath = Annotated[
    str | None,
    typer.Argument(help="Rclone Google Doc path. Omit when TARGET is a saved pair."),
]
ExactComparison = Annotated[
    bool,
    typer.Option(
        "--exact",
        "--raw",
        help="Disable Google Docs formatting normalization and compare exact Markdown.",
    ),
]


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"gdrive-md {__version__}")
        raise typer.Exit()


def _configure_logging(level: LogLevel) -> None:
    numeric_level = getattr(logging, level.value)
    handler = RichHandler(
        console=error_console,
        rich_tracebacks=True,
        show_path=False,
    )
    handler.setLevel(numeric_level)
    logging.basicConfig(
        level=logging.WARNING,
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[handler],
        force=True,
    )
    logging.getLogger("gdrive_md").setLevel(numeric_level)
    logger.debug("Logging initialized at %s", level.value)


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True),
    ] = False,
    log_level: Annotated[
        LogLevel,
        typer.Option(
            "--log-level",
            "-log",
            "-l",
            help="Set diagnostic logging verbosity.",
            case_sensitive=False,
            envvar="GDRIVE_MD_LOG_LEVEL",
        ),
    ] = LogLevel.WARNING,
) -> None:
    """Manage a local Markdown file and its native Google Docs counterpart."""
    _configure_logging(log_level)


def _fail(message: str, *, code: int = 2) -> None:
    error_console.print(f"[bold red]Error:[/bold red] {message}")
    raise typer.Exit(code)


def _read_local(path: Path) -> str:
    try:
        content = path.read_text(encoding="utf-8")
        logger.debug("Read %d bytes from local file: %s", len(content.encode()), path)
        return content
    except FileNotFoundError:
        _fail(f"Local file does not exist: {path}")
    except OSError as error:
        _fail(f"Unable to read {path}: {error}")


def _read_remote(path: str) -> str:
    try:
        return rclone.read_markdown(path)
    except rclone.RcloneError as error:
        _fail(f"Unable to read the Google Doc at {path}: {error}")


def _resolve_target(target: str, remote_path: str | None) -> tuple[Path, str]:
    if remote_path is not None:
        local_file = Path(target).expanduser()
        logger.debug("Using explicit paths: local=%s remote=%s", local_file, remote_path)
        return local_file, remote_path

    try:
        pair = config.get_pair(target)
    except config.ConfigError as error:
        _fail(str(error))
    local_file = Path(pair.local).expanduser()
    logger.debug("Resolved pair %s: local=%s remote=%s", target, local_file, pair.remote)
    return local_file, pair.remote


def _resolve_remote_target(target: str) -> str:
    if ":" in target:
        return target
    try:
        return config.get_pair(target).remote
    except config.ConfigError as error:
        _fail(str(error))


def _render_diff(lines: list[str]) -> None:
    for line in lines:
        style = None
        if line.startswith("+++") or line.startswith("---"):
            style = "bold"
        elif line.startswith("+"):
            style = "green"
        elif line.startswith("-"):
            style = "red"
        elif line.startswith("@@"):
            style = "cyan"
        console.print(Text(line, style=style), soft_wrap=True, overflow="ignore")


def _show_diff(
    before: str,
    after: str,
    *,
    before_label: str,
    after_label: str,
    exact: bool = False,
) -> bool:
    lines = markdown_diff(
        before,
        after,
        before_label=before_label,
        after_label=after_label,
        normalize=not exact,
    )
    if lines:
        _render_diff(lines)
        return True
    console.print("[green]No meaningful differences.[/green]")
    return False


@app.command("diff")
def diff_command(
    target: Target,
    remote_path: OptionalRemotePath = None,
    exact: ExactComparison = False,
    exit_code: Annotated[
        bool,
        typer.Option(help="Exit with status 1 when differences are found."),
    ] = False,
) -> None:
    """Compare a local Markdown file with a Google Doc without changing either."""
    logger.info("Comparing local Markdown with Google Doc")
    local_file, remote_path = _resolve_target(target, remote_path)
    local_content = _read_local(local_file)
    remote_content = _read_remote(remote_path)
    changed = _show_diff(
        local_content,
        remote_content,
        before_label=f"local: {local_file}",
        after_label=f"Google Doc: {remote_path}",
        exact=exact,
    )
    if changed and exit_code:
        raise typer.Exit(1)
    logger.info("Comparison completed; meaningful differences=%s", changed)


@app.command()
def pull(
    target: Target,
    remote_path: OptionalRemotePath = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Overwrite the local file without prompting."),
    ] = False,
) -> None:
    """Export a Google Doc as Markdown and replace the local file."""
    logger.info("Preparing to pull Google Doc to local Markdown")
    local_file, remote_path = _resolve_target(target, remote_path)
    remote_content = _read_remote(remote_path)
    local_exists = local_file.exists()

    if local_exists:
        local_content = _read_local(local_file)
        if local_content == remote_content:
            console.print("[green]Already synchronized; nothing to pull.[/green]")
            return
        _show_diff(
            local_content,
            remote_content,
            before_label=f"local: {local_file}",
            after_label=f"Google Doc: {remote_path}",
        )
        if not yes and not typer.confirm(f"Overwrite local file {local_file}?"):
            raise typer.Abort()

    local_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        rclone.pull(remote_path, local_file)
    except rclone.RcloneError as error:
        _fail(f"Pull failed: {error}")
    console.print(f"[green]Pulled Google Doc to {local_file}.[/green]")
    logger.info("Pull completed")


@app.command("align-local")
def align_local(
    target: Target,
    remote_path: OptionalRemotePath = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Align the local file without prompting."),
    ] = False,
) -> None:
    """Adopt Google-exported formatting when meaningful content already matches."""
    logger.info("Checking whether local Markdown can be aligned with Google Docs formatting")
    local_file, remote_path = _resolve_target(target, remote_path)
    local_content = _read_local(local_file)
    remote_content = _read_remote(remote_path)

    if local_content == remote_content:
        console.print("[green]Local Markdown already matches the exact Google export.[/green]")
        return

    meaningful_diff = markdown_diff(
        local_content,
        remote_content,
        before_label=f"local: {local_file}",
        after_label=f"Google Doc: {remote_path}",
        normalize=True,
    )
    if meaningful_diff:
        _render_diff(meaningful_diff)
        _fail(
            "Meaningful content differs; refusing formatting-only alignment. "
            "Review the changes and use pull if the Google Doc should replace the local file."
        )

    console.print("[cyan]Exact formatting differences to adopt locally:[/cyan]")
    _show_diff(
        local_content,
        remote_content,
        before_label=f"local: {local_file}",
        after_label=f"Google Doc: {remote_path}",
        exact=True,
    )
    if not yes and not typer.confirm(f"Adopt Google-exported formatting in {local_file}?"):
        raise typer.Abort()

    try:
        rclone.pull(remote_path, local_file)
    except rclone.RcloneError as error:
        _fail(f"Alignment failed: {error}")
    console.print(f"[green]Aligned local Markdown with the Google export: {local_file}.[/green]")
    logger.info("Local formatting alignment completed")


@app.command()
def push(
    target: Target,
    remote_path: OptionalRemotePath = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Update the Google Doc without prompting."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(help="Ask rclone to preview the transfer without changing Drive."),
    ] = False,
    create: Annotated[
        bool,
        typer.Option(help="Allow creation when the remote Google Doc does not exist."),
    ] = False,
    exact: ExactComparison = False,
) -> None:
    """Import local Markdown into an existing native Google Doc."""
    logger.info("Preparing to push local Markdown to Google Doc")
    local_file, remote_path = _resolve_target(target, remote_path)
    local_content = _read_local(local_file)
    remote_exists = rclone.exists(remote_path)

    if not remote_exists and not create:
        _fail("Remote document does not exist. Check the path or pass --create to create it.")

    if remote_exists:
        remote_content = _read_remote(remote_path)
        if local_content == remote_content:
            console.print("[green]Already synchronized; nothing to push.[/green]")
            return
        changed = _show_diff(
            remote_content,
            local_content,
            before_label=f"Google Doc: {remote_path}",
            after_label=f"local: {local_file}",
            exact=exact,
        )
        if not changed:
            console.print(
                "[green]Only Google Docs formatting differences were found; push skipped.[/green]"
            )
            console.print(
                "Use [bold]diff --exact[/bold] to inspect the serialized Markdown differences."
            )
            logger.info("Push skipped because meaningful content is synchronized")
            return
        console.print(
            "[bold yellow]Warning:[/bold yellow] rclone imports Markdown by replacing the "
            "Google Doc's full contents. Version history may show a whole-document replacement."
        )

    action = "Create" if not remote_exists else "Update"
    if not dry_run and not yes and not typer.confirm(f"{action} Google Doc at {remote_path}?"):
        raise typer.Abort()

    try:
        rclone.push(local_file, remote_path, dry_run=dry_run)
    except rclone.RcloneError as error:
        _fail(f"Push failed: {error}")

    if dry_run:
        console.print("[yellow]Dry run completed; Drive was not changed.[/yellow]")
    else:
        console.print(f"[green]{action}d Google Doc from {local_file}.[/green]")
    logger.info("Push completed; dry_run=%s", dry_run)


def _wait_for_remote_object(remote_path: str, *, attempts: int = 5) -> rclone.RemoteObject:
    last_error: rclone.RcloneError | None = None
    for attempt in range(attempts):
        try:
            return rclone.stat(remote_path)
        except rclone.RcloneError as error:
            last_error = error
            if attempt + 1 < attempts:
                time.sleep(1)
    raise rclone.RcloneError(str(last_error))


@app.command()
def patch(
    target: Target,
    remote_path: OptionalRemotePath = None,
    dry_run: Annotated[
        bool,
        typer.Option(help="Build and display the structural plan without changing the target."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Apply the reviewed structural patch without prompting."),
    ] = False,
    keep_temporary: Annotated[
        bool,
        typer.Option(help="Keep the converted source document for troubleshooting."),
    ] = False,
) -> None:
    """Patch a Google Doc structurally to preserve granular version history."""
    local_file, target_remote = _resolve_target(target, remote_path)
    try:
        workspace = config.conversion_workspace()
    except config.ConfigError as error:
        _fail(str(error))
    logger.debug("Using global conversion workspace: %s", workspace)
    local_content = _read_local(local_file)
    remote_content = _read_remote(target_remote)
    changed = _show_diff(
        remote_content,
        local_content,
        before_label=f"Google Doc: {target_remote}",
        after_label=f"local: {local_file}",
    )
    if not changed:
        console.print("[green]No meaningful content changes to patch.[/green]")
        return
    console.print(
        "[yellow]Review the diff above carefully: the structural patch makes the Google Doc "
        "match the local Markdown.[/yellow]"
    )

    temporary_remote = f"{workspace}/.gdrive-md-source-{uuid.uuid4().hex}.md"
    temporary_created = False
    temporary_id: str | None = None
    client: DocsClient | None = None

    try:
        logger.info("Creating temporary Google-converted source in %s", workspace)
        rclone.push(local_file, temporary_remote)
        temporary_created = True
        source_object = _wait_for_remote_object(temporary_remote)
        temporary_id = source_object.object_id
        target_object = rclone.stat(target_remote)
        if not source_object.object_id or not target_object.object_id:
            _fail("Drive did not return document IDs for source and target")

        client = DocsClient.from_rclone(workspace)
        source_document = client.get_document(source_object.object_id)
        target_document = client.get_document(target_object.object_id)
        target_blocks, source_blocks, regions = build_plan(target_document, source_document)

        if not regions:
            console.print("[green]Google Doc structure already matches the local Markdown.[/green]")
            return

        console.print(f"[cyan]Structural patch plan: {len(regions)} region(s)[/cyan]")
        for number, region in enumerate(regions, start=1):
            console.print(f"  {number}. {region.summary(target_blocks, source_blocks)}")

        console.print(
            "[yellow]The patch uses revision-locked Google Docs API operations. "
            "It will not fall back to rclone replacement.[/yellow]"
        )
        if dry_run:
            console.print("[green]Dry run completed; the target document was not changed.[/green]")
            return
        if not yes and not typer.confirm(f"Apply this structural patch to {target_remote}?"):
            raise typer.Abort()

        patcher = StructuralPatcher(
            client,
            target_document_id=target_object.object_id,
            source_document=source_document,
        )
        patcher.apply(regions)
        console.print("[green]Structural Google Docs patch completed successfully.[/green]")
        logger.info("History-preserving structural patch completed")
    except (rclone.RcloneError, GoogleApiError, PatchError) as error:
        _fail(f"Structural patch failed: {error}")
    finally:
        if temporary_created and not keep_temporary:
            try:
                if client is not None and temporary_id:
                    client.trash_drive_file(temporary_id)
                else:
                    rclone.delete_file(temporary_remote)
                logger.info("Moved temporary conversion document to Drive trash")
            except (rclone.RcloneError, GoogleApiError) as cleanup_error:
                error_console.print(
                    "[yellow]Warning:[/yellow] Unable to remove temporary document "
                    f"{temporary_remote}: {cleanup_error}"
                )


@app.command("list")
def list_command(
    remote_folder: Annotated[str, typer.Argument(help="Rclone path to a Drive folder.")],
    depth: Annotated[int, typer.Option(min=1, help="Maximum listing depth.")] = 1,
) -> None:
    """List a Drive folder, including object IDs and exported Markdown names."""
    try:
        output = rclone.list_folder(remote_folder, max_depth=depth)
    except rclone.RcloneError as error:
        _fail(f"Unable to list {remote_folder}: {error}")
    typer.echo(output, nl=False)


@app.command()
def url(
    target: Annotated[
        str,
        typer.Argument(help="A saved pair name, or an rclone Google Doc path."),
    ],
) -> None:
    """Print an editor URL from the Drive object ID without changing sharing."""
    remote_path = _resolve_remote_target(target)
    try:
        item = rclone.stat(remote_path)
    except rclone.RcloneError as error:
        _fail(f"Unable to inspect {remote_path}: {error}")
    if not item.object_id:
        _fail("rclone did not return a Drive object ID")
    typer.echo(f"https://docs.google.com/document/d/{item.object_id}/edit")


@app.command("revoke-public-link")
def revoke_public_link(
    target: Annotated[
        str,
        typer.Argument(help="A saved pair name, or an rclone Google Doc path."),
    ],
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Revoke link access without prompting."),
    ] = False,
) -> None:
    """Remove public link access previously created by `rclone link`."""
    remote_path = _resolve_remote_target(target)
    if not yes and not typer.confirm(f"Revoke public link access for {remote_path}?"):
        raise typer.Abort()
    try:
        rclone.revoke_public_link(remote_path)
    except rclone.RcloneError as error:
        _fail(f"Unable to revoke public link: {error}")
    console.print("[green]Public link access revoked.[/green]")


@pair_app.command("add")
def pair_add(
    name: Annotated[str, typer.Argument(help="Short name used by sync commands.")],
    local_file: Annotated[Path, typer.Argument(help="Local Markdown file path.")],
    remote_path: Annotated[str, typer.Argument(help="Rclone Google Doc path.")],
    replace: Annotated[
        bool,
        typer.Option(help="Replace an existing pair with the same name."),
    ] = False,
) -> None:
    """Save a frequently used local Markdown and Google Doc pair."""
    local_file = local_file.expanduser().resolve()
    if not local_file.is_file():
        _fail(f"Local file does not exist: {local_file}")
    if ":" not in remote_path:
        _fail("Remote path must include an rclone remote name followed by a colon.")
    try:
        config.add_pair(
            name,
            config.Pair(local=str(local_file), remote=remote_path),
            replace=replace,
        )
    except config.ConfigError as error:
        _fail(str(error))
    console.print(f"[green]Saved pair {name}.[/green]")


@pair_app.command("list")
def pair_list() -> None:
    """List saved local/remote pairs."""
    try:
        pairs = config.load_pairs()
    except config.ConfigError as error:
        _fail(str(error))
    if not pairs:
        console.print("No saved pairs.")
        return
    for name, pair in sorted(pairs.items()):
        console.print(f"[bold]{name}[/bold]")
        console.print(f"  local:  {pair.local}", markup=False)
        console.print(f"  remote: {pair.remote}", markup=False)


@pair_app.command("show")
def pair_show(name: Annotated[str, typer.Argument(help="Saved pair name.")]) -> None:
    """Show one saved pair and the registry location."""
    try:
        pair = config.get_pair(name)
    except config.ConfigError as error:
        _fail(str(error))
    console.print(f"name:   {name}", markup=False)
    console.print(f"local:  {pair.local}", markup=False)
    console.print(f"remote: {pair.remote}", markup=False)
    console.print(f"config: {config.config_path()}", markup=False)


@pair_app.command("remove")
def pair_remove(
    name: Annotated[str, typer.Argument(help="Saved pair name.")],
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Remove the pair without prompting."),
    ] = False,
) -> None:
    """Remove a saved pair without changing either file."""
    if not yes and not typer.confirm(f"Remove saved pair {name}?"):
        raise typer.Abort()
    try:
        config.remove_pair(name)
    except config.ConfigError as error:
        _fail(str(error))
    console.print(f"[green]Removed pair {name}.[/green]")


@workspace_app.command("set")
def workspace_set(
    remote_folder: Annotated[
        str,
        typer.Argument(help="Rclone folder used only for temporary conversion documents."),
    ],
) -> None:
    """Set the global temporary conversion workspace."""
    try:
        path = config.save_conversion_workspace(remote_folder)
    except config.ConfigError as error:
        _fail(str(error))
    console.print(f"[green]Conversion workspace set to {remote_folder.rstrip('/')}.[/green]")
    console.print(f"config: {path}", markup=False)


@workspace_app.command("show")
def workspace_show() -> None:
    """Show the global temporary conversion workspace."""
    try:
        workspace = config.conversion_workspace()
    except config.ConfigError as error:
        _fail(str(error))
    console.print(f"workspace: {workspace}", markup=False)
    console.print(f"config: {config.settings_path()}", markup=False)


@app.command()
def doctor() -> None:
    """Check rclone availability and show configured remote names."""
    if not rclone.executable():
        _fail("rclone is not installed or is not available on PATH")
    try:
        console.print(f"rclone: [green]{rclone.version()}[/green]")
        configured = rclone.remotes()
    except rclone.RcloneError as error:
        _fail(str(error))
    if configured:
        console.print("Configured remotes: " + ", ".join(configured))
    else:
        console.print("[yellow]No rclone remotes are configured.[/yellow]")


if __name__ == "__main__":
    app()
