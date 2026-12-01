"""Unit tests for the HubSpot mapper and integration entry point."""

from __future__ import annotations

import logging

import pytest

from src.integrations.hubspot import fetch, map_contact


class TestMapContact:
    def test_maps_all_contact_fields(self):
        payload = {
            "id": "987",
            "properties": {
                "firstname": "  Ada ",
                "lastname": " Lovelace  ",
                "email": "  ADA@Example.COM ",
                "jobtitle": "Analyst",
                "company": "Computing Engines",
                "ignored": "value",
            },
        }

        assert map_contact(payload) == {
            "provider_id": "hubspot",
            "external_id": "987",
            "full_name": "Ada Lovelace",
            "primary_email": "ada@example.com",
            "job_title": "Analyst",
            "company_name": "Computing Engines",
            "custom_fields": {},
        }

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"id": "1", "properties": None},
            {"id": "2", "properties": "invalid"},
            None,
            [],
        ],
    )
    def test_missing_or_malformed_values_map_without_raising(self, payload):
        result = map_contact(payload)
        assert result == {
            "provider_id": "hubspot",
            "external_id": payload.get("id") if isinstance(payload, dict) else None,
            "full_name": "",
            "primary_email": None,
            "job_title": None,
            "company_name": None,
            "custom_fields": {},
        }

    def test_empty_name_and_empty_optional_fields(self):
        result = map_contact(
            {
                "id": "x",
                "properties": {
                    "firstname": None,
                    "lastname": "   ",
                    "email": "  ",
                    "jobtitle": "",
                    "company": "",
                },
            }
        )
        assert result["full_name"] == ""
        assert result["primary_email"] is None
        assert result["job_title"] is None
        assert result["company_name"] is None

    def test_non_string_property_values_are_tolerated(self):
        result = map_contact(
            {"id": None, "properties": {"firstname": 3, "lastname": [], "email": 7}}
        )
        assert result["external_id"] is None
        assert result["full_name"] == ""
        assert result["primary_email"] is None


class TestFetch:
    def test_fetch_is_exported_as_public_integration_entry_point(self):
        from src.integrations import hubspot

        assert hubspot.__all__ == ["fetch"]
        assert callable(hubspot.fetch)
        assert hubspot.fetch is fetch

    @pytest.fixture(autouse=True)
    def required_base_url(self, monkeypatch):
        monkeypatch.setenv("HUBSPOT_BASE_URL", "https://api.hubapi.com")

    def test_fetch_maps_page_and_tags_data_type(self, monkeypatch):
        monkeypatch.setattr("src.integrations.hubspot.get_access_token", lambda: "test-token")
        pages = [
            {
                "results": [
                    {
                        "id": "11",
                        "properties": {
                            "firstname": "Grace",
                            "lastname": "Hopper",
                            "email": "grace@example.test",
                            "jobtitle": None,
                            "company": None,
                        },
                    }
                ]
            }
        ]
        calls = []

        def fake_request(token, after=None):
            calls.append((token, after))
            return pages.pop(0)

        monkeypatch.setattr("src.integrations.hubspot.request_contacts_page", fake_request)
        result = fetch(lambda data_type: [])

        assert calls == [("test-token", None)]
        assert result == [
            {
                "data_type": "contact",
                "data": {
                    "provider_id": "hubspot",
                    "external_id": "11",
                    "full_name": "Grace Hopper",
                    "primary_email": "grace@example.test",
                    "job_title": None,
                    "company_name": None,
                    "custom_fields": {},
                },
            }
        ]

    def test_fetch_follows_after_cursor_and_combines_pages(self, monkeypatch):
        monkeypatch.setattr("src.integrations.hubspot.get_access_token", lambda: "token")
        pages = iter(
            [
                {
                    "results": [{"id": "first", "properties": {"firstname": "First"}}],
                    "paging": {"next": {"after": "cursor-2", "link": "ignored"}},
                },
                {"results": [{"id": "second", "properties": {"lastname": "Second"}}]}, 
            ]
        )
        calls = []

        def fake_request(token, after=None):
            calls.append((token, after))
            return next(pages)

        monkeypatch.setattr("src.integrations.hubspot.request_contacts_page", fake_request)
        result = fetch(lambda data_type: [])

        assert calls == [("token", None), ("token", "cursor-2")]
        assert [item["data"]["external_id"] for item in result] == ["first", "second"]
        assert [item["data_type"] for item in result] == ["contact", "contact"]

    def test_mapping_value_error_is_logged_and_skipped(self, monkeypatch, caplog):
        monkeypatch.setattr("src.integrations.hubspot.get_access_token", lambda: "token")
        monkeypatch.setattr(
            "src.integrations.hubspot.request_contacts_page",
            lambda token, after=None: {"results": [{"id": "bad"}, {"id": "good"}]},
        )

        def mapper(record):
            if record["id"] == "bad":
                raise ValueError("invalid test record")
            return map_contact(record)

        monkeypatch.setattr("src.integrations.hubspot.map_contact", mapper)
        with caplog.at_level(logging.WARNING, logger="src.integrations.hubspot"):
            result = fetch(lambda data_type: [])

        assert [row["data"]["external_id"] for row in result] == ["good"]
        assert "bad" in caplog.text
        assert "invalid test record" in caplog.text

    @pytest.mark.parametrize(
        "key", ["HUBSPOT_BASE_URL", "HUBSPOT_ACCESS_TOKEN"]
    )
    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_missing_or_empty_credentials_fail_before_request(
        self, monkeypatch, key, value
    ):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
        with pytest.raises(RuntimeError, match=key):
            fetch(lambda data_type: [])

    def test_request_uses_hubspot_contract_without_archived_contacts(
        self, monkeypatch
    ):
        from src.integrations import hubspot

        monkeypatch.setenv("HUBSPOT_BASE_URL", "https://hub.example.test/")
        captured = {}

        class FakeResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"results": []}

        def fake_get(url, **kwargs):
            captured["url"] = url
            captured.update(kwargs)
            return FakeResponse()

        monkeypatch.setattr(hubspot.requests, "get", fake_get)
        assert hubspot.request_contacts_page("private-token", "cursor-2") == {
            "results": []
        }
        assert captured == {
            "url": "https://hub.example.test/crm/v3/objects/contacts",
            "headers": {"Authorization": "Bearer private-token"},
            "params": {
                "limit": 100,
                "properties": "firstname,lastname,email,jobtitle,company",
                "after": "cursor-2",
            },
            "timeout": 30,
        }

    def test_repeated_pagination_cursor_fails_instead_of_looping(self, monkeypatch):
        monkeypatch.setattr("src.integrations.hubspot.get_access_token", lambda: "token")
        monkeypatch.setattr(
            "src.integrations.hubspot.request_contacts_page",
            lambda token, after=None: {
                "results": [],
                "paging": {"next": {"after": "same"}},
            },
        )
        with pytest.raises(RuntimeError, match="cursor repeated"):
            fetch(lambda data_type: [])
