"""Salesforce integration entry point and mapping exports."""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import urlsplit

import requests

from .contact_mapping import map_contact

logger = logging.getLogger(__name__)

DATA_TYPE = "contact"
API_VERSION = "v60.0"
SOQL_QUERY = (
    "SELECT Id, Name, FirstName, LastName, Email, Title, Account.Name "
    "FROM Contact"
)
_REQUEST_TIMEOUT_SECONDS = 30


def _request_token(endpoint: str, client_id: str, client_secret: str) -> Any:
    """Acquire an OAuth client-credentials token (replaceable test seam)."""
    url = f"{endpoint.rstrip('/')}/services/oauth2/token"
    try:
        response = requests.post(
            url,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        body = getattr(getattr(exc, "response", None), "text", None)
        details = f"HTTP status={status}; response_body={body[:1000]!r}" if body else f"HTTP status={status}"
        raise RuntimeError(f"Salesforce token request failed for {url}: {details}; error={exc}") from exc
    except ValueError as exc:
        raise RuntimeError(f"Salesforce token response from {url} was not valid JSON: {exc}") from exc


def _request_json(
    url: str, *, access_token: str, params: dict[str, str] | None = None
) -> Any:
    """Issue an authenticated Salesforce API GET (replaceable test seam)."""
    try:
        response = requests.get(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            params=params,
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        body = getattr(getattr(exc, "response", None), "text", None)
        details = f"HTTP status={status}; response_body={body[:1000]!r}" if body else f"HTTP status={status}"
        raise RuntimeError(f"Salesforce API GET failed for {url}: {details}; error={exc}") from exc
    except ValueError as exc:
        raise RuntimeError(f"Salesforce API response from {url} was not valid JSON: {exc}") from exc


def _required_environment_value(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise RuntimeError(f"Required Salesforce environment variable {name} is missing or empty")
    return value.strip()


def _continuation_url(instance_url: str, next_records_url: Any) -> str:
    """Combine Salesforce's verbatim relative continuation path with its instance URL."""
    if not isinstance(next_records_url, str) or not next_records_url.startswith("/"):
        raise RuntimeError(
            "Invalid Salesforce pagination response: done is false but "
            f"nextRecordsUrl is not an absolute-path reference: {next_records_url!r}"
        )
    parsed = urlsplit(next_records_url)
    if parsed.scheme or parsed.netloc:
        raise RuntimeError(
            "Invalid Salesforce pagination response: nextRecordsUrl must be relative "
            f"to instance_url, got {next_records_url!r}"
        )
    return f"{instance_url.rstrip('/')}{next_records_url}"


def fetch(get_stored: Any) -> list[dict[str, Any]]:
    """Fetch all Salesforce Contacts and return host-compatible contact records.

    ``get_stored`` is accepted to satisfy the host plug-in contract. This
    provider fetch is a complete pull and does not need existing stored rows.
    """
    # Read all credentials before doing any network I/O so configuration errors
    # are deterministic and never result in a partial provider request.
    endpoint = _required_environment_value("SALESFORCE_ENDPOINT")
    client_id = _required_environment_value("SALESFORCE_CLIENT_ID")
    client_secret = _required_environment_value("SALESFORCE_CLIENT_SECRET")

    token_response = _request_token(endpoint, client_id, client_secret)
    if not isinstance(token_response, dict):
        raise RuntimeError(
            "Invalid Salesforce token response: expected a JSON object, got "
            f"{type(token_response).__name__}"
        )
    access_token = token_response.get("access_token")
    instance_url = token_response.get("instance_url")
    if not isinstance(access_token, str) or not access_token.strip():
        raise RuntimeError("Invalid Salesforce token response: missing non-empty access_token")
    if not isinstance(instance_url, str) or not instance_url.strip():
        raise RuntimeError("Invalid Salesforce token response: missing non-empty instance_url")
    instance_url = instance_url.strip().rstrip("/")
    parsed_instance = urlsplit(instance_url)
    if parsed_instance.scheme not in {"http", "https"} or not parsed_instance.netloc:
        raise RuntimeError(
            "Invalid Salesforce token response: instance_url must be an absolute HTTP(S) URL, "
            f"got {instance_url!r}"
        )

    query_url = f"{instance_url}/services/data/{API_VERSION}/query/"
    page = _request_json(query_url, access_token=access_token, params={"q": SOQL_QUERY})
    records: list[Any] = []
    seen_continuations: set[str] = set()

    while True:
        if not isinstance(page, dict):
            raise RuntimeError(
                "Invalid Salesforce query response: expected a JSON object, got "
                f"{type(page).__name__}"
            )
        page_records = page.get("records")
        done = page.get("done")
        if not isinstance(page_records, list):
            raise RuntimeError("Invalid Salesforce query response: records must be a JSON array")
        if not isinstance(done, bool):
            raise RuntimeError("Invalid Salesforce query response: done must be a boolean")
        records.extend(page_records)
        if done:
            break

        next_url = _continuation_url(instance_url, page.get("nextRecordsUrl"))
        if next_url in seen_continuations:
            raise RuntimeError(
                "Invalid Salesforce pagination response: repeated nextRecordsUrl would "
                f"cause an infinite loop ({next_url})"
            )
        seen_continuations.add(next_url)
        page = _request_json(next_url, access_token=access_token)

    mapped: list[dict[str, Any]] = []
    for record in records:
        record_id = record.get("Id") if isinstance(record, dict) else None
        try:
            data = map_contact(record)
        except ValueError as exc:
            logger.warning(
                "Skipping Salesforce Contact record %r because mapping failed: %s",
                record_id,
                exc,
            )
            continue
        mapped.append({"data_type": DATA_TYPE, "data": data})
    return mapped


__all__ = ["DATA_TYPE", "fetch", "map_contact"]
