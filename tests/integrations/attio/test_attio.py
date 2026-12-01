from __future__ import annotations

from typing import Any

import pytest

from src.integrations import attio


SAMPLE_PERSON = {
    "id": {"record_id": "person-123"},
    "values": {
        "name": [{"full_name": "  Ada Lovelace  ", "first_name": "Ada", "last_name": "Lovelace"}],
        "email_addresses": [{"email_address": " ADA@EXAMPLE.COM "}],
        "job_title": [{"value": "Mathematician"}],
        "company": [{"target_record_id": "company-456"}],
        "phone_numbers": [{"phone_number": "+1 555 0100"}],
        "linkedin": [{"value": "https://linkedin.example/ada"}],
        "description": [{"value": "Analytical engine pioneer"}],
        "twitter": [{"value": "must not be copied"}],
    },
}


class TestMapPersonToContact:
    def test_maps_contract_fields_and_does_not_copy_unselected_attributes(self):
        result = attio.map_person_to_contact(SAMPLE_PERSON)

        assert result == {
            "provider_id": "attio",
            "external_id": "person-123",
            "full_name": "Ada Lovelace",
            "primary_email": "ada@example.com",
            "job_title": "Mathematician",
            "company_name": None,
            "custom_fields": {
                "company_record_id": "company-456",
                "phone_number": "+1 555 0100",
                "linkedin": "https://linkedin.example/ada",
                "description": "Analytical engine pioneer",
            },
        }
        assert "twitter" not in result
        assert set(result) == {
            "provider_id", "external_id", "full_name", "primary_email",
            "job_title", "company_name", "custom_fields",
        }

    @pytest.mark.parametrize(
        "name, expected",
        [
            ({"full_name": "  Full Name  ", "first_name": "Ignored", "last_name": "Name"}, "Full Name"),
            ({"full_name": "", "first_name": " Grace ", "last_name": " Hopper "}, "Grace Hopper"),
            ({"first_name": None, "last_name": " Hopper "}, "Hopper"),
            ({}, ""),
        ],
    )
    def test_name_derivation(self, name: dict[str, Any], expected: str):
        assert attio.map_person_to_contact({"values": {"name": [name]}})["full_name"] == expected

    def test_empty_and_malformed_content_maps_without_raising(self):
        result = attio.map_person_to_contact(
            {"id": None, "values": {"name": [], "email_addresses": [None], "job_title": None}}
        )
        assert result["external_id"] is None
        assert result["full_name"] == ""
        assert result["primary_email"] is None
        assert result["job_title"] is None
        assert result["custom_fields"] == {
            "company_record_id": None,
            "phone_number": None,
            "linkedin": None,
            "description": None,
        }
        assert attio.map_person_to_contact(None)["full_name"] == ""

    def test_primary_email_normalizes_only_whitespace_and_case(self):
        result = attio.map_person_to_contact(
            {"values": {"email_addresses": [{"email_address": " NOT AN EMAIL "}]}}
        )
        assert result["primary_email"] == "not an email"


class TestFetch:
    def test_fetch_maps_records_and_tags_data_type(self, monkeypatch):
        monkeypatch.setenv("ATTIO_ACCESS_TOKEN", "test-token")
        monkeypatch.setenv("ATTIO_BASE_URL", "https://attio.example")
        calls = []

        def fake_request(token: str, offset: int):
            calls.append((token, offset))
            return [SAMPLE_PERSON]

        monkeypatch.setattr(attio, "_request_page", fake_request)
        stored_calls = []

        def get_stored(data_type: str):
            stored_calls.append(data_type)
            return []

        assert attio.fetch(get_stored) == [
            {"data_type": "contact", "data": attio.map_person_to_contact(SAMPLE_PERSON)}
        ]
        assert calls == [("test-token", 0)]
        assert stored_calls == []

    def test_fetch_paginates_until_short_page_and_includes_both_pages(self, monkeypatch):
        monkeypatch.setenv("ATTIO_ACCESS_TOKEN", "test-token")
        monkeypatch.setenv("ATTIO_BASE_URL", "https://attio.example")
        first_page = [
            {"id": {"record_id": f"person-{index}"}, "values": {}}
            for index in range(attio._PAGE_SIZE)
        ]
        second_page = [{"id": {"record_id": "last-person"}, "values": {}}]
        calls = []

        def fake_request(token: str, offset: int):
            calls.append((token, offset))
            return first_page if offset == 0 else second_page

        monkeypatch.setattr(attio, "_request_page", fake_request)
        result = attio.fetch(lambda _kind: [])

        assert calls == [("test-token", 0), ("test-token", attio._PAGE_SIZE)]
        assert len(result) == attio._PAGE_SIZE + 1
        assert result[0]["data"]["external_id"] == "person-0"
        assert result[-1]["data"]["external_id"] == "last-person"
        assert all(record["data_type"] == "contact" for record in result)

    @pytest.mark.parametrize("variable", ["ATTIO_ACCESS_TOKEN", "ATTIO_BASE_URL"])
    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_missing_or_empty_required_configuration_fails_before_http(self, monkeypatch, variable, value):
        monkeypatch.setenv("ATTIO_ACCESS_TOKEN", "test-token")
        monkeypatch.setenv("ATTIO_BASE_URL", "https://attio.example")
        if value is None:
            monkeypatch.delenv(variable, raising=False)
        else:
            monkeypatch.setenv(variable, value)
        monkeypatch.setattr(
            attio, "_request_page", lambda *_args: pytest.fail("HTTP seam must not be called")
        )
        with pytest.raises(RuntimeError, match=variable):
            attio.fetch(lambda _kind: [])

    def test_request_page_uses_configured_url_auth_and_pinned_query(self, monkeypatch):
        monkeypatch.setenv("ATTIO_BASE_URL", "https://attio.example/")
        captured = {}

        class FakeResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"data": [{"id": {"record_id": "person-1"}}]}

        def fake_post(url, **kwargs):
            captured.update(url=url, **kwargs)
            return FakeResponse()

        monkeypatch.setattr(attio.requests, "post", fake_post)
        result = attio._request_page("workspace-token", 1000)

        assert result == [{"id": {"record_id": "person-1"}}]
        assert captured["url"] == "https://attio.example/v2/objects/people/records/query"
        assert captured["headers"]["Authorization"] == "Bearer workspace-token"
        assert captured["json"] == {
            "limit": 500,
            "offset": 1000,
            "sorts": [{"direction": "asc", "attribute": "created_at", "field": "value"}],
        }
        assert captured["timeout"] == 30

    def test_provider_http_failures_propagate(self, monkeypatch):
        monkeypatch.setenv("ATTIO_ACCESS_TOKEN", "test-token")
        monkeypatch.setenv("ATTIO_BASE_URL", "https://attio.example")

        def fail(_token, offset):
            raise RuntimeError(f"provider failure at offset {offset}")

        monkeypatch.setattr(attio, "_request_page", fail)
        with pytest.raises(RuntimeError, match="provider failure at offset 0"):
            attio.fetch(lambda _kind: [])
