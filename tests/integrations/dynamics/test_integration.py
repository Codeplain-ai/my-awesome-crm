from __future__ import annotations

from typing import Any

import pytest

from src.integrations import dynamics


class FakeResponse:
    def __init__(self, payload: Any, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        return self.payload


def set_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DYNAMICS_ENDPOINT", "https://example.crm4.dynamics.com/")
    monkeypatch.setenv("DYNAMICS_TENANT_ID", "tenant-123")
    monkeypatch.setenv("DYNAMICS_CLIENT_ID", "client-456")
    monkeypatch.setenv("DYNAMICS_CLIENT_SECRET", "secret-789")


class TestFetch:
    def test_fetch_is_exported_from_package(self) -> None:
        assert callable(dynamics.fetch)
        assert dynamics.fetch is getattr(dynamics, "fetch")

    @pytest.mark.parametrize(
        "missing_key",
        [
            "DYNAMICS_ENDPOINT",
            "DYNAMICS_TENANT_ID",
            "DYNAMICS_CLIENT_ID",
            "DYNAMICS_CLIENT_SECRET",
        ],
    )
    def test_missing_or_empty_credentials_name_environment_variable(
        self, monkeypatch: pytest.MonkeyPatch, missing_key: str
    ) -> None:
        set_credentials(monkeypatch)
        monkeypatch.setenv(missing_key, "   ")

        with pytest.raises(RuntimeError, match=missing_key):
            dynamics.fetch(lambda _data_type: [])

    def test_fetch_authenticates_and_reads_all_pages(self, monkeypatch: pytest.MonkeyPatch) -> None:
        set_credentials(monkeypatch)
        first_contact = {
            "contactid": "contact-1",
            "fullname": "  Ada Lovelace ",
            "emailaddress1": " ADA@EXAMPLE.COM ",
            "parentcustomerid_account": {"name": " Analytical Engines "},
            "@odata.etag": 'W/"1"',
        }
        second_contact = {
            "contactid": "contact-2",
            "firstname": "Grace",
            "lastname": "Hopper",
            "jobtitle": "Engineer",
        }
        continuation = "https://example.crm4.dynamics.com/api/data/v9.2/contacts?$skiptoken=opaque%2Ftoken"
        responses = [
            FakeResponse({"access_token": "bearer-token"}),
            FakeResponse({"value": [first_contact], "@odata.nextLink": continuation}),
            FakeResponse({"value": [second_contact]}),
        ]
        calls: list[tuple[str, str, dict[str, Any]]] = []

        def fake_request(method: str, url: str, **kwargs: Any) -> FakeResponse:
            calls.append((method, url, kwargs))
            return responses.pop(0)

        monkeypatch.setattr(dynamics, "_http_request", fake_request)
        get_stored_calls: list[str] = []

        def get_stored(data_type: str) -> list[dict[str, Any]]:
            get_stored_calls.append(data_type)
            return []

        results = dynamics.fetch(get_stored)

        assert get_stored_calls == []
        assert results == [
            {
                "data_type": "contact",
                "data": {
                    "provider_id": "dynamics",
                    "external_id": "contact-1",
                    "full_name": "Ada Lovelace",
                    "primary_email": "ada@example.com",
                    "job_title": None,
                    "company_name": "Analytical Engines",
                    "custom_fields": {},
                },
            },
            {
                "data_type": "contact",
                "data": {
                    "provider_id": "dynamics",
                    "external_id": "contact-2",
                    "full_name": "Grace Hopper",
                    "primary_email": None,
                    "job_title": "Engineer",
                    "company_name": None,
                    "custom_fields": {},
                },
            },
        ]
        assert len(calls) == 3
        token_method, token_url, token_kwargs = calls[0]
        assert token_method == "POST"
        assert token_url == (
            "https://example.crm4.dynamics.com/identity/tenant-123/oauth2/v2.0/token"
        )
        assert token_kwargs["data"] == {
            "grant_type": "client_credentials",
            "client_id": "client-456",
            "client_secret": "secret-789",
            "scope": "https://example.crm4.dynamics.com/.default",
        }
        first_method, first_url, first_kwargs = calls[1]
        assert first_method == "GET"
        assert first_url == "https://example.crm4.dynamics.com/api/data/v9.2/contacts"
        assert first_kwargs["params"] == {
            "$select": "contactid,fullname,firstname,lastname,emailaddress1,jobtitle",
            "$expand": "parentcustomerid_account($select=name)",
        }
        assert first_kwargs["headers"] == {
            "Authorization": "Bearer bearer-token",
            "Accept": "application/json",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
        }
        assert calls[2][1] == continuation
        assert "params" not in calls[2][2]

    def test_mapping_value_error_skips_record_and_continues(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        set_credentials(monkeypatch)
        responses = [
            FakeResponse({"access_token": "token"}),
            FakeResponse(
                {
                    "value": [
                        {"contactid": "bad"},
                        {"contactid": "good", "fullname": "Good Contact"},
                    ]
                }
            ),
        ]
        monkeypatch.setattr(dynamics, "_http_request", lambda *_args, **_kwargs: responses.pop(0))
        real_map_contact = dynamics.map_contact

        def map_with_one_failure(record: Any) -> dict[str, Any]:
            if isinstance(record, dict) and record.get("contactid") == "bad":
                raise ValueError("invalid contact fields")
            return real_map_contact(record)

        monkeypatch.setattr(dynamics, "map_contact", map_with_one_failure)
        results = dynamics.fetch(lambda _data_type: [])

        assert [item["data"]["external_id"] for item in results] == ["good"]
        assert len(results) == 1
        assert any(
            "bad" in record.message and "invalid contact fields" in record.message
            for record in caplog.records
        )

    def test_provider_http_errors_propagate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        set_credentials(monkeypatch)

        def failing_request(*_args: Any, **_kwargs: Any) -> FakeResponse:
            raise OSError("provider unavailable")

        monkeypatch.setattr(dynamics, "_http_request", failing_request)
        with pytest.raises(OSError, match="provider unavailable"):
            dynamics.fetch(lambda _data_type: [])

    def test_missing_access_token_is_a_clear_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        set_credentials(monkeypatch)
        monkeypatch.setattr(
            dynamics,
            "_http_request",
            lambda *_args, **_kwargs: FakeResponse({"token_type": "Bearer"}),
        )

        with pytest.raises(RuntimeError, match="access_token"):
            dynamics.fetch(lambda _data_type: [])
