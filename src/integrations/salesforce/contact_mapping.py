"""Pure Salesforce Contact-to-contact-data mapping."""

from __future__ import annotations

from typing import Any


_CONSUMED_FIELDS = frozenset(
    {"Id", "Name", "FirstName", "LastName", "Email", "Title", "Account"}
)


def _nonempty_string(value: Any) -> str | None:
    """Return a non-blank string value, preserving its original whitespace."""
    if isinstance(value, str) and value.strip():
        return value
    return None


def _name_part(value: Any) -> str:
    """Normalize a name component without allowing malformed content to fail."""
    return value.strip() if isinstance(value, str) else ""


def _without_api_metadata(value: Any) -> Any:
    """Copy nested JSON-like values while dropping Salesforce attributes keys."""
    if isinstance(value, dict):
        return {
            key: _without_api_metadata(nested)
            for key, nested in value.items()
            if key != "attributes"
        }
    if isinstance(value, list):
        return [_without_api_metadata(item) for item in value]
    return value


def map_contact(record: Any) -> dict[str, Any]:
    """Map one Salesforce Contact API record to the conventional contact shape.

    Mapping is intentionally best-effort and performs no validation or I/O. A
    non-dictionary or malformed record is treated as an empty record, ensuring
    record content never causes this function to raise.
    """
    source = record if isinstance(record, dict) else {}

    explicit_name = source.get("Name")
    if isinstance(explicit_name, str) and explicit_name.strip():
        full_name = explicit_name.strip()
    else:
        full_name = " ".join(
            part
            for part in (
                _name_part(source.get("FirstName")),
                _name_part(source.get("LastName")),
            )
            if part
        )

    email = source.get("Email")
    primary_email = email.strip().lower() if isinstance(email, str) and email.strip() else None

    title = _nonempty_string(source.get("Title"))

    account = source.get("Account")
    account_name = account.get("Name") if isinstance(account, dict) else None
    company_name = _nonempty_string(account_name)

    custom_fields = {
        key: _without_api_metadata(value)
        for key, value in source.items()
        if key not in _CONSUMED_FIELDS and key != "attributes"
    }

    return {
        "provider_id": "salesforce",
        "external_id": source.get("Id"),
        "full_name": full_name,
        "primary_email": primary_email,
        "job_title": title,
        "company_name": company_name,
        "custom_fields": custom_fields,
    }
