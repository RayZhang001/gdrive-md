"""Google Docs API access using an existing rclone OAuth identity."""

from __future__ import annotations

import json
import logging
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


class GoogleApiError(RuntimeError):
    """Raised when Google API authentication or a request fails."""


def remote_name(remote_path: str) -> str:
    """Extract a named rclone remote from a remote path."""
    name, separator, _ = remote_path.partition(":")
    if not separator or not name:
        raise GoogleApiError(f"A named rclone remote is required: {remote_path}")
    return name


def access_token(remote: str) -> str:
    """Refresh and return an rclone remote's OAuth access token without logging it."""
    try:
        subprocess.run(
            ["rclone", "about", f"{remote}:"],
            check=True,
            capture_output=True,
            text=True,
        )
        result = subprocess.run(
            ["rclone", "config", "dump"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        raise GoogleApiError(f"Unable to refresh rclone OAuth credentials: {detail}") from error

    try:
        configuration = json.loads(result.stdout)
        token_value = configuration[remote]["token"]
        token = json.loads(token_value) if isinstance(token_value, str) else token_value
        value = token["access_token"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise GoogleApiError(
            f"Unable to read an OAuth access token for rclone remote {remote}"
        ) from error

    logger.debug("Refreshed Google OAuth access through rclone remote %s", remote)
    return value


@dataclass
class DocsClient:
    """Minimal Google Docs REST client."""

    token: str
    timeout: int = 30

    @classmethod
    def from_rclone(cls, remote_path: str) -> DocsClient:
        name = remote_name(remote_path)
        return cls(token=access_token(name))

    def _request(
        self,
        url: str,
        *,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Authorization": f"Bearer {self.token}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        logger.debug("Google Docs API request: %s %s", method, url)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError as error:
            raw_detail = error.read().decode(errors="replace")
            try:
                api_error = json.loads(raw_detail).get("error", {})
                message = api_error.get("message", raw_detail)
                status = api_error.get("status", error.reason)
            except json.JSONDecodeError:
                message = raw_detail or error.reason
                status = error.reason
            raise GoogleApiError(
                f"Google Docs API HTTP {error.code} {status}: {message}"
            ) from error
        except (urllib.error.URLError, TimeoutError) as error:
            raise GoogleApiError(f"Google Docs API request failed: {error}") from error
        logger.debug("Google Docs API request completed successfully")
        return result

    def get_document(self, document_id: str) -> dict[str, Any]:
        return self._request(f"https://docs.googleapis.com/v1/documents/{document_id}")

    def batch_update(
        self,
        document_id: str,
        requests: list[dict[str, Any]],
        *,
        revision_id: str,
    ) -> dict[str, Any]:
        if not requests:
            raise GoogleApiError("Refusing to send an empty Google Docs update")
        logger.debug("Submitting %d revision-locked Docs API request(s)", len(requests))
        return self._request(
            f"https://docs.googleapis.com/v1/documents/{document_id}:batchUpdate",
            method="POST",
            payload={
                "requests": requests,
                "writeControl": {"requiredRevisionId": revision_id},
            },
        )

    def trash_drive_file(self, file_id: str) -> dict[str, Any]:
        """Move a Drive object to trash by ID."""
        return self._request(
            f"https://www.googleapis.com/drive/v3/files/{file_id}?supportsAllDrives=true",
            method="PATCH",
            payload={"trashed": True},
        )
