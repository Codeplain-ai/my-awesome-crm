from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_PROVIDER_ID = "dynamics"
_CONSUMED_FIELDS = {
    "contactid",
    "fullname",
    "firstname",
    "lastname",
    "emailaddress1",
    "jobtitle",
    "parentcustomerid_account",
}


def _string_value(value: Any) -> str | None:
    """Return a non-blank string without changing its surrounding whitespace."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value


def _trimmed_string(value: Any) -> str | None:
    result = _string_value(value)
    return result.strip() if result is not None else None


def map_contact(record: Any) -> dict[str, Any]:
    """Map a Dynamics contact record into the common contact representation."""
    source: Mapping[str, Any] = record if isinstance(record, Mapping) else {}

    full_name = _trimmed_string(source.get("fullname"))
    if full_name is None:
        first_name = _trimmed_string(source.get("firstname"))
        last_name = _trimmed_string(source.get("lastname"))
        full_name = " ".join(
            part for part in (first_name, last_name) if part is not None
        )

    email = _trimmed_string(source.get("emailaddress1"))
    if email is not None:
        email = email.lower()

    job_title = _string_value(source.get("jobtitle"))

    account = source.get("parentcustomerid_account")
    company_name = (
        _trimmed_string(account.get("name"))
        if isinstance(account, Mapping)
        else None
    )

    custom_fields = {
        key: value
        for key, value in source.items()
        if isinstance(key, str)
        and key.casefold() not in _CONSUMED_FIELDS
        and "@odata" not in key.casefold()
    }

    return {
        "provider_id": _PROVIDER_ID,
        "external_id": source.get("contactid"),
        "full_name": full_name,
        "primary_email": email,
        "job_title": job_title,
        "company_name": company_name,
        "custom_fields": custom_fields,
    }
