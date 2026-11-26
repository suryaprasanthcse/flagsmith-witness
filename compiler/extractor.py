"""Acquire a Flagsmith SDK environment document without logging its contents."""

import json
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ExtractionError(RuntimeError):
    """A sanitized extraction failure."""


def decode_document(raw):
    try:
        doc = json.loads(raw)
    except (UnicodeError, ValueError):
        raise ExtractionError("Environment document is not valid JSON") from None
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("api_key"), str)
        or not isinstance(doc.get("project"), dict)
        or not isinstance(doc.get("feature_states"), list)
    ):
        raise ExtractionError("Response is not a Flagsmith environment document")
    return doc


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def extract_http(base_url, server_key, *, timeout=20):
    """Read the committed document from the server-side SDK endpoint."""
    if not isinstance(server_key, str) or not server_key.startswith("ser.") or len(server_key) <= 4:
        raise ExtractionError("A server-side Flagsmith key is required")
    try:
        base = urlsplit(base_url)
        if (
            base.scheme not in ("http", "https") or not base.hostname or base.username is not None
            or base.query or base.fragment
        ):
            raise ValueError
        suffix = "/environment-document/" if base.path.rstrip("/").endswith("/api/v1") else "/api/v1/environment-document/"
        request = Request(
            base_url.rstrip("/") + suffix,
            headers={"Accept": "application/json", "X-Environment-Key": server_key},
        )
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            return decode_document(response.read())
    except HTTPError as error:
        error.close()
        raise ExtractionError(f"Environment document request returned HTTP {error.code}") from None
    except (URLError, OSError, ValueError):
        raise ExtractionError("Environment document request failed") from None


def extract_cli(*, executable="flagsmith", environment=None, cwd=None, timeout=30, env=None):
    """Read the committed document via the official Flagsmith CLI context."""
    command = [str(executable), "environment", "document", "--json", "--no-input"]
    if environment is not None:
        command.extend(("--", environment))
    try:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise ExtractionError("Flagsmith CLI could not complete") from None
    if result.returncode:
        raise ExtractionError(f"Flagsmith CLI returned exit code {result.returncode}")
    return decode_document(result.stdout)


def extract_in_transaction(environment_id, *, using="default"):
    """Read a fresh SDK document on the caller's active Django transaction."""
    from django.db import connections
    from environments.models import Environment
    from util.mappers.sdk import map_environment_to_sdk_document
    from util.renderers import PydanticJSONRenderer

    if not connections[using].in_atomic_block:
        raise ExtractionError("In-transaction extraction requires an active atomic block")
    manager = Environment.objects.db_manager(using)
    environment = manager.filter_for_document_builder(pk=environment_id).get()
    return decode_document(PydanticJSONRenderer().render(map_environment_to_sdk_document(environment)))
