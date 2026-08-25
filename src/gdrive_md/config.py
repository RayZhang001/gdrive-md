"""Persistent local/remote pair configuration."""

from __future__ import annotations

import csv
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

_PAIR_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
logger = logging.getLogger(__name__)


class ConfigError(RuntimeError):
    """Raised when pair configuration is invalid or unavailable."""


@dataclass(frozen=True)
class Pair:
    local: str
    remote: str


def config_path() -> Path:
    """Return the pair registry path, honoring standard configuration variables."""
    override = os.environ.get("GDRIVE_MD_CONFIG")
    if override:
        path = Path(override).expanduser()
        logger.debug("Using pair registry from GDRIVE_MD_CONFIG: %s", path)
        return path

    config_home = os.environ.get("XDG_CONFIG_HOME")
    root = Path(config_home).expanduser() if config_home else Path.home() / ".config"
    path = root / "gdrive-md" / "pairs.csv"
    logger.debug("Using pair registry: %s", path)
    return path


def settings_path() -> Path:
    """Return the global utility settings path beside the pair registry."""
    return config_path().with_name("settings.csv")


def conversion_workspace() -> str:
    """Read the global remote folder used for temporary Google Doc conversion."""
    path = settings_path()
    if not path.exists():
        raise ConfigError(
            f"Conversion workspace is not configured. Add it with `gdrive-md workspace set`. "
            f"Settings file: {path}"
        )
    try:
        with path.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != ["key", "value"]:
                raise ConfigError(f"Invalid header in {path}; expected: key,value")
            values = {row.get("key", "").strip(): row.get("value", "").strip() for row in reader}
    except ConfigError:
        raise
    except (OSError, csv.Error) as error:
        raise ConfigError(f"Unable to read settings {path}: {error}") from error

    workspace = values.get("conversion_workspace", "")
    if ":" not in workspace or workspace.endswith(":") or workspace.lower().endswith(".md"):
        raise ConfigError(
            f"Invalid conversion workspace in {path}; expected a remote folder such as "
            "`my-drive:_tmp`."
        )
    return workspace.rstrip("/")


def save_conversion_workspace(workspace: str) -> Path:
    """Persist the global remote folder used for temporary conversion."""
    workspace = workspace.strip().rstrip("/")
    if ":" not in workspace or workspace.endswith(":") or workspace.lower().endswith(".md"):
        raise ConfigError("Conversion workspace must be a remote folder such as `my-drive:_tmp`.")
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as temporary:
            writer = csv.writer(temporary)
            writer.writerow(["key", "value"])
            writer.writerow(["conversion_workspace", workspace])
            temporary_name = temporary.name
        Path(temporary_name).replace(path)
    except OSError as error:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)
        raise ConfigError(f"Unable to write settings {path}: {error}") from error
    logger.debug("Saved conversion workspace %s to %s", workspace, path)
    return path


def validate_name(name: str) -> None:
    if not _PAIR_NAME.fullmatch(name):
        raise ConfigError(
            "Pair names must start with a letter or number and contain only letters, "
            "numbers, dots, underscores, or hyphens."
        )


def load_pairs() -> dict[str, Pair]:
    path = config_path()
    if not path.exists():
        logger.debug("Pair registry does not exist yet: %s", path)
        return {}

    try:
        with path.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != ["name", "local", "remote"]:
                raise ConfigError(f"Invalid header in {path}; expected: name,local,remote")

            pairs: dict[str, Pair] = {}
            for row_number, row in enumerate(reader, start=2):
                name = row.get("name", "").strip()
                local = row.get("local", "").strip()
                remote = row.get("remote", "").strip()
                if not name or not local or not remote:
                    raise ConfigError(f"Incomplete pair on line {row_number} of {path}")
                validate_name(name)
                if name in pairs:
                    raise ConfigError(f"Duplicate pair name on line {row_number}: {name}")
                pairs[name] = Pair(local=local, remote=remote)
            logger.debug("Loaded %d saved pair(s) from %s", len(pairs), path)
            return pairs
    except ConfigError:
        raise
    except (OSError, csv.Error) as error:
        raise ConfigError(f"Unable to read pair registry {path}: {error}") from error


def save_pairs(pairs: dict[str, Pair]) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            delete=False,
        ) as temporary:
            writer = csv.writer(temporary)
            writer.writerow(["name", "local", "remote"])
            for name, pair in sorted(pairs.items()):
                writer.writerow([name, pair.local, pair.remote])
            temporary_name = temporary.name
        Path(temporary_name).replace(path)
        logger.debug("Saved %d pair(s) to %s", len(pairs), path)
    except OSError as error:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)
        raise ConfigError(f"Unable to write pair registry {path}: {error}") from error


def add_pair(name: str, pair: Pair, *, replace: bool = False) -> None:
    validate_name(name)
    pairs = load_pairs()
    if name in pairs and not replace:
        raise ConfigError(f"Pair already exists: {name}. Pass --replace to update it.")
    pairs[name] = pair
    save_pairs(pairs)


def get_pair(name: str) -> Pair:
    pairs = load_pairs()
    try:
        return pairs[name]
    except KeyError as error:
        raise ConfigError(f"Unknown pair: {name}. Add it with `gdrive-md pair add`.") from error


def remove_pair(name: str) -> Pair:
    pairs = load_pairs()
    try:
        pair = pairs.pop(name)
    except KeyError as error:
        raise ConfigError(f"Unknown pair: {name}") from error
    save_pairs(pairs)
    return pair
