from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

import requests

from .mapping import map_contact

__all__ = ["fetch", "map_contact"]

_LOGGER = logging.getLogger(__name__)

_CONTACTS_PATH = "/api/data/v9.2/contacts"
_CONTACTS_PARAMS = {
    "$select": "contactid,fullname,firstname,lastname,emailaddress1,jobtitle",
    "$expand": "parentcustomerid_account($select=name)",
}
_ODATA_HEADERS = {
    "Accept": "application/json",
    "OData-MaxVersion": "4.0",
    "OData-Version": "4.0",
}


def _http_request(method: str, url: str, **kwargs: Any) -> Any:
    """Make an HTTP request; kept separate so callers can replace it in tests."""
    return requests.request(method, url, **kwargs)


def _required_environment_value(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise RuntimeError(f"Required environment variable {name} is missing or empty")
    return value.strip()


def _normalize_endpoint(endpoint: str) -> str:
    endpoint = endpoint.rstrip("/")
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError(
            "Environment variable DYNAMICS_ENDPOINT must be an absolute HTTP(S) URL; "
            f"received {endpoint!r}"
        )
    return endpoint


def _response_json(response: Any, *, description: str) -> Any:
    response.raise_for_status()
    try:
        return response.json()
    except Exception as exc:
        raise RuntimeError(
            f"Dynamics {description} response did not contain valid JSON: {exc}"
        ) from exc


def _get_access_token(endpoint: str, tenant_id: str, client_id: str, client_secret: str) -> str:
    token_url = f"{endpoint}/identity/{tenant_id}/oauth2/v2.0/token"
    response = _http_request(
        "POST",
        token_url,
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": f"{endpoint}/.default",
        },
    )
    payload = _response_json(response, description="token")
    if not isinstance(payload, Mapping):
        raise RuntimeError(
            "Dynamics token response must be a JSON object containing access_token"
        )

    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise RuntimeError(
            "Dynamics token response is missing a non-empty access_token"
        )
    return access_token.strip()


def fetch(
    get_stored: Callable[[str], Any],
) -> list[dict[str, Any]]:
    """Fetch Dynamics contacts and return them in the integration's common format.

    ``get_stored`` is accepted for compatibility with the integration interface.
    Dynamics fetching does not need to read stored records.
    """
    del get_stored

    endpoint = _normalize_endpoint(_required_environment_value("DYNAMICS_ENDPOINT"))
    tenant_id = _required_environment_value("DYNAMICS_TENANT_ID")
    client_id = _required_environment_value("DYNAMICS_CLIENT_ID")
    client_secret = _required_environment_value("DYNAMICS_CLIENT_SECRET")

    access_token = _get_access_token(endpoint, tenant_id, client_id, client_secret)
    headers = {
        "Authorization": f"Bearer {access_token}",
        **_ODATA_HEADERS,
    }

    next_url: str | None = f"{endpoint}{_CONTACTS_PATH}"
    first_page = True
    seen_urls: set[str] = set()
    results: list[dict[str, Any]] = []

    while next_url is not None:
        if next_url in seen_urls:
            raise RuntimeError(
                f"Dynamics contacts response repeated a pagination URL: {next_url!r}"
            )
        seen_urls.add(next_url)

        request_kwargs: dict[str, Any] = {"headers": headers}
        if first_page:
            request_kwargs["params"] = _CONTACTS_PARAMS
        response = _http_request("GET", next_url, **request_kwargs)
        payload = _response_json(response, description="contacts")

        if not isinstance(payload, Mapping):
            raise RuntimeError(
                "Dynamics contacts response must be a JSON object containing a value list"
            )
        records = payload.get("value", [])
        if not isinstance(records, list):
            raise RuntimeError(
                "Dynamics contacts response field 'value' must be a list; "
                f"received {type(records).__name__}"
            )

        for record in records:
            try:
                mapped = map_contact(record)
            except ValueError as exc:
                identifier = (
                    record.get("contactid")
                    if isinstance(record, Mapping)
                    else None
                )
                _LOGGER.warning(
                    "Skipping Dynamics contact %r because mapping failed: %s",
                    identifier,
                    exc,
                )
                continue
            results.append({"data_type": "contact", "data": mapped})

        continuation = payload.get("@odata.nextLink")
        if continuation is None:
            next_url = None
        elif isinstance(continuation, str) and continuation.strip():
            next_url = continuation
        else:
            raise RuntimeError(
                "Dynamics contacts response field '@odata.nextLink' must be a "
                "non-empty URL string when present"
            )
        first_page = False

    return results
