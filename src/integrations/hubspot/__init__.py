"""HubSpot contacts integration and pure contact mapping."""

from __future__ import annotations

import logging
import os
from typing import Any

import requests

logger = logging.getLogger(__name__)

DATA_TYPE = "contact"
API_PATH = "/crm/v3/objects/contacts"
CONTACT_PROPERTIES = "firstname,lastname,email,jobtitle,company"
PAGE_LIMIT = 100
REQUEST_TIMEOUT_SECONDS = 30

# Public plug-in contract consumed by the host integration loader.
__all__ = ["fetch"]


def map_contact(record: Any) -> dict[str, Any]:
    """Map one HubSpot contact payload to the conventional contact shape.

    This function is intentionally tolerant of absent and malformed provider
    content. Provider I/O and credential errors belong to :func:`fetch`.
    """
    if not isinstance(record, dict):
        record = {}

    record_id = record.get("id")
    properties = record.get("properties")
    if not isinstance(properties, dict):
        properties = {}

    first = properties.get("firstname")
    last = properties.get("lastname")
    first = first if isinstance(first, str) else ""
    last = last if isinstance(last, str) else ""
    full_name = " ".join(part.strip() for part in (first, last) if part.strip())

    email = properties.get("email")
    if isinstance(email, str):
        email = email.strip().lower() or None
    else:
        email = None

    job_title = properties.get("jobtitle")
    if not isinstance(job_title, str) or not job_title:
        job_title = None

    company_name = properties.get("company")
    if not isinstance(company_name, str) or not company_name:
        company_name = None

    return {
        "provider_id": "hubspot",
        "external_id": record_id,
        "full_name": full_name,
        "primary_email": email,
        "job_title": job_title,
        "company_name": company_name,
        "custom_fields": {},
    }


def get_access_token() -> str:
    """Read the HubSpot private-app token at runtime."""
    token = os.environ.get("HUBSPOT_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Missing HubSpot credentials: HUBSPOT_ACCESS_TOKEN is unset or empty"
        )
    return token


def get_base_url() -> str:
    """Read and validate the required HubSpot API base URL at runtime."""
    base_url = os.environ.get("HUBSPOT_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError(
            "Missing HubSpot configuration: HUBSPOT_BASE_URL is unset or empty"
        )
    return base_url


def request_contacts_page(token: str, after: str | None = None) -> Any:
    """Fetch one contacts page; this is the HTTP seam used by unit tests."""
    base_url = get_base_url()
    params: dict[str, Any] = {
        "limit": PAGE_LIMIT,
        "properties": CONTACT_PROPERTIES,
    }
    if after is not None:
        params["after"] = after

    url = f"{base_url}{API_PATH}"
    try:
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        raise RuntimeError(
            f"HubSpot contacts request failed (url={url!r}, after={after!r}): {exc}"
        ) from exc
    except ValueError as exc:
        raise RuntimeError(
            f"HubSpot contacts response was not valid JSON (url={url!r}, after={after!r}): {exc}"
        ) from exc


def fetch(get_stored: Any) -> list[dict[str, Any]]:
    """Fetch all HubSpot contact pages and return host plug-in records.

    ``get_stored`` is accepted to satisfy the host integration contract. This
    integration returns the provider batch and leaves upsert behavior to the
    host; it does not need to read stored records.
    """
    del get_stored
    # Validate all required configuration at the entry point, before any API
    # access. Keeping this here also makes behavior consistent when tests or
    # callers replace the HTTP request seam.
    get_base_url()
    token = get_access_token()
    output: list[dict[str, Any]] = []
    after: str | None = None
    seen_cursors: set[str] = set()

    while True:
        page = request_contacts_page(token, after)
        if not isinstance(page, dict):
            raise RuntimeError(
                f"Malformed HubSpot contacts page (after={after!r}): expected an object, "
                f"received {type(page).__name__}"
            )
        results = page.get("results")
        if not isinstance(results, list):
            raise RuntimeError(
                f"Malformed HubSpot contacts page (after={after!r}): 'results' must be a list"
            )

        for record in results:
            record_id = record.get("id") if isinstance(record, dict) else None
            try:
                mapped = map_contact(record)
            except ValueError as exc:
                logger.warning(
                    "Skipping HubSpot contact %r because mapping failed: %s",
                    record_id,
                    exc,
                )
                continue
            output.append({"data_type": DATA_TYPE, "data": mapped})

        paging = page.get("paging")
        next_page = paging.get("next") if isinstance(paging, dict) else None
        cursor = next_page.get("after") if isinstance(next_page, dict) else None
        if cursor is None:
            break
        if not isinstance(cursor, str) or not cursor:
            raise RuntimeError(
                f"Malformed HubSpot pagination cursor (after={after!r}): expected a non-empty string"
            )
        if cursor in seen_cursors:
            raise RuntimeError(
                f"HubSpot pagination cursor repeated (cursor={cursor!r}, current_after={after!r}); "
                "aborting to prevent an infinite request loop"
            )
        seen_cursors.add(cursor)
        after = cursor

    return output
