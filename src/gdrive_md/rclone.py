"""Small, explicit wrapper around the rclone CLI."""

from __future__ import annotations

import json
import logging
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class RcloneError(RuntimeError):
    """Raised when an rclone command fails."""


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RemoteObject:
    path: str
    object_id: str
    mime_type: str
    is_dir: bool


def executable() -> str | None:
    return shutil.which("rclone")


def _run(args: list[str], *, capture: bool = True) -> subprocess.CompletedProcess[str]:
    command = ["rclone", *args]
    logger.debug("Running command: %s", shlex.join(command))
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=capture,
            text=True,
        )
    except FileNotFoundError as error:
        raise RcloneError("rclone is not installed or is not available on PATH") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or str(error)).strip()
        raise RcloneError(detail) from error
    logger.debug("rclone command completed successfully")
    return result


def version() -> str:
    return _run(["version"]).stdout.splitlines()[0]


def remotes() -> list[str]:
    return [line.rstrip(":") for line in _run(["listremotes"]).stdout.splitlines() if line]


def read_markdown(remote_path: str) -> str:
    content = _run(["cat", remote_path, "--drive-export-formats", "md"]).stdout
    logger.debug("Read %d bytes from remote document: %s", len(content.encode()), remote_path)
    return content


def stat(remote_path: str) -> RemoteObject:
    result = _run(["lsjson", remote_path, "--stat", "--drive-export-formats", "md"])
    data = json.loads(result.stdout)
    return RemoteObject(
        path=data.get("Path", remote_path),
        object_id=data.get("ID", ""),
        mime_type=data.get("MimeType", ""),
        is_dir=data.get("IsDir", False),
    )


def exists(remote_path: str) -> bool:
    try:
        stat(remote_path)
    except RcloneError:
        logger.debug("Remote object was not found: %s", remote_path)
        return False
    logger.debug("Remote object exists: %s", remote_path)
    return True


def list_folder(remote_folder: str, *, max_depth: int = 1) -> str:
    return _run(
        [
            "lsf",
            remote_folder,
            "--max-depth",
            str(max_depth),
            "--format",
            "pismt",
            "--drive-export-formats",
            "md",
        ]
    ).stdout


def pull(remote_path: str, local_path: Path) -> None:
    _run(
        [
            "copyto",
            remote_path,
            str(local_path),
            "--drive-export-formats",
            "md",
            "--verbose",
        ],
        capture=False,
    )


def push(local_path: Path, remote_path: str, *, dry_run: bool = False) -> None:
    args = [
        "copyto",
        str(local_path),
        remote_path,
        "--drive-export-formats",
        "md",
        "--drive-import-formats",
        "md",
        "--verbose",
    ]
    if dry_run:
        args.append("--dry-run")
    _run(args, capture=False)


def delete_file(remote_path: str) -> None:
    """Move one remote file to trash using the backend's normal delete behavior."""
    _run(["deletefile", remote_path, "--verbose"], capture=False)


def revoke_public_link(remote_path: str) -> None:
    _run(
        [
            "link",
            "--unlink",
            remote_path,
            "--drive-export-formats",
            "md",
        ],
        capture=False,
    )
