"""Attio people integration and pure PersonRecord-to-contact mapping."""

from __future__ import annotations

import logging
import os
from typing import Any, Callable

import requests

logger = logging.getLogger(__name__)

DATA_TYPE = "contact"
_PAGE_SIZE = 500
_TIMEOUT_SECONDS = 30
_PEOPLE_QUERY_PATH = "/v2/objects/people/records/query"
_SORTS = [{"direction": "asc", "attribute": "created_at", "field": "value"}]


def _first_value(values: Any) -> dict[str, Any] | None:
    """Return the first value object from an Attio attribute array, if usable."""
    if not isinstance(values, list) or not values:
        return None
    first = values[0]
    return first if isinstance(first, dict) else None


def _field(value: dict[str, Any] | None, name: str) -> Any:
    """Read an optional field while tolerating malformed provider values."""
    if value is None:
        return None
    result = value.get(name)
    return None if result is None or result == "" else result


def map_person_to_contact(record: Any) -> dict[str, Any]:
    """Map one Attio people record to the conventional contact payload.

    This function intentionally performs no I/O and does not reject malformed
    record content. Missing or structurally invalid values map to ``None`` (or
    an empty name), while the output always has the contract's exact keys.
    """
    person = record if isinstance(record, dict) else {}
    values = person.get("values")
    if not isinstance(values, dict):
        values = {}

    name_value = _first_value(values.get("name"))
    full_name: Any = _field(name_value, "full_name")
    if isinstance(full_name, str):
        full_name = full_name.strip()
    else:
        full_name = None
    if not full_name:
        first_name = _field(name_value, "first_name")
        last_name = _field(name_value, "last_name")
        first_name = first_name.strip() if isinstance(first_name, str) else ""
        last_name = last_name.strip() if isinstance(last_name, str) else ""
        full_name = " ".join(part for part in (first_name, last_name) if part).strip()

    email_value = _first_value(values.get("email_addresses"))
    email: Any = _field(email_value, "email_address")
    if isinstance(email, str):
        email = email.strip().lower() or None
    elif email is not None:
        # Email values are expected to be strings. Do not let malformed values
        # cause record mapping to fail or leak surprising objects into output.
        email = None

    record_id: Any = None
    identifier = person.get("id")
    if isinstance(identifier, dict):
        record_id = identifier.get("record_id")

    return {
        "provider_id": "attio",
        "external_id": record_id,
        "full_name": full_name,
        "primary_email": email,
        "job_title": _field(_first_value(values.get("job_title")), "value"),
        "company_name": None,
        "custom_fields": {
            "company_record_id": _field(_first_value(values.get("company")), "target_record_id"),
            "phone_number": _field(_first_value(values.get("phone_numbers")), "phone_number"),
            "linkedin": _field(_first_value(values.get("linkedin")), "value"),
            "description": _field(_first_value(values.get("description")), "value"),
        },
    }


def _get_access_token() -> str:
    """Read the Attio workspace token at runtime from its documented variable."""
    token = os.environ.get("ATTIO_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Attio credentials are missing: ATTIO_ACCESS_TOKEN must contain a "
            "workspace access token with record_permission:read and "
            "object_configuration:read scopes."
        )
    return token


def _get_base_url() -> str:
    """Read and validate the Attio API base URL from its documented variable."""
    base_url = os.environ.get("ATTIO_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        raise RuntimeError(
            "Attio configuration is missing: ATTIO_BASE_URL must contain the API "
            "base URL without the /v2 path."
        )
    return base_url


def _request_page(token: str, offset: int) -> list[dict[str, Any]]:
    """Request one query page; kept as the sole provider HTTP access seam."""
    base_url = _get_base_url()
    url = f"{base_url}{_PEOPLE_QUERY_PATH}"
    body = {"limit": _PAGE_SIZE, "offset": offset, "sorts": _SORTS}
    try:
        response = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=body,
            timeout=_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise RuntimeError(
            f"Attio people query failed at {url} (offset={offset}, limit={_PAGE_SIZE}): {exc}"
        ) from exc
    except ValueError as exc:
        raise RuntimeError(
            f"Attio returned invalid JSON at {url} (offset={offset}): {exc}"
        ) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise RuntimeError(
            "Attio people query returned an invalid response: expected an object "
            f"containing a data array (offset={offset}, url={url})."
        )
    return payload["data"]


def fetch(get_stored: Callable[[str], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Fetch and map every live Attio person, returning host plug-in records."""
    # This integration performs a full provider query; get_stored is accepted to
    # honor the host plug-in contract and is intentionally not used to filter it.
    del get_stored
    token = _get_access_token()
    _get_base_url()
    output: list[dict[str, Any]] = []
    offset = 0

    while True:
        page = _request_page(token, offset)
        for person in page:
            identifier = None
            if isinstance(person, dict) and isinstance(person.get("id"), dict):
                identifier = person["id"].get("record_id")
            try:
                contact = map_person_to_contact(person)
            except ValueError as exc:
                logger.warning(
                    "Skipping Attio person record %r: mapping failed: %s",
                    identifier,
                    exc,
                )
                continue
            output.append({"data_type": DATA_TYPE, "data": contact})

        if len(page) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE

    return output


__all__ = ["DATA_TYPE", "fetch", "map_person_to_contact"]
