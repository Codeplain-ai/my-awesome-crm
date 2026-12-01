import logging

import pytest

from src.integrations import salesforce


def test_fetch_is_exported_from_salesforce_package():
    from src.integrations.salesforce import fetch

    assert callable(fetch)
    assert fetch is salesforce.fetch
    assert "fetch" in salesforce.__all__


@pytest.fixture
def credentials(monkeypatch):
    monkeypatch.setenv("SALESFORCE_ENDPOINT", "https://login.example.test/")
    monkeypatch.setenv("SALESFORCE_CLIENT_ID", "client-key")
    monkeypatch.setenv("SALESFORCE_CLIENT_SECRET", "client-secret")


def test_fetch_uses_token_instance_url_and_returns_mapped_contacts(credentials, monkeypatch):
    token_calls = []
    api_calls = []

    def token(endpoint, client_id, client_secret):
        token_calls.append((endpoint, client_id, client_secret))
        return {
            "access_token": "access-token",
            "instance_url": "https://instance.example.test",
            "token_type": "Bearer",
        }

    def get_json(url, *, access_token, params=None):
        api_calls.append((url, access_token, params))
        return {
            "totalSize": 1,
            "done": True,
            "records": [
                {
                    "attributes": {"type": "Contact", "url": "/Contact/003"},
                    "Id": "003ABC",
                    "Name": " Ada Lovelace ",
                    "Email": " ADA@EXAMPLE.TEST ",
                    "Title": "Analyst",
                    "Account": {"attributes": {"type": "Account"}, "Name": "Engines"},
                    "Department": "Research",
                }
            ],
        }

    monkeypatch.setattr(salesforce, "_request_token", token)
    monkeypatch.setattr(salesforce, "_request_json", get_json)

    result = salesforce.fetch(lambda data_type: [])

    assert token_calls == [("https://login.example.test/", "client-key", "client-secret")]
    assert api_calls == [
        (
            "https://instance.example.test/services/data/v60.0/query/",
            "access-token",
            {"q": "SELECT Id, Name, FirstName, LastName, Email, Title, Account.Name FROM Contact"},
        )
    ]
    assert result == [
        {
            "data_type": "contact",
            "data": {
                "provider_id": "salesforce",
                "external_id": "003ABC",
                "full_name": "Ada Lovelace",
                "primary_email": "ada@example.test",
                "job_title": "Analyst",
                "company_name": "Engines",
                "custom_fields": {"Department": "Research"},
            },
        }
    ]


@pytest.mark.parametrize(
    "missing_name",
    ["SALESFORCE_ENDPOINT", "SALESFORCE_CLIENT_ID", "SALESFORCE_CLIENT_SECRET"],
)
@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_or_empty_credentials_name_variable(monkeypatch, missing_name, value):
    for name, valid in {
        "SALESFORCE_ENDPOINT": "https://login.example.test",
        "SALESFORCE_CLIENT_ID": "key",
        "SALESFORCE_CLIENT_SECRET": "secret",
    }.items():
        monkeypatch.setenv(name, valid)
    if value is None:
        monkeypatch.delenv(missing_name, raising=False)
    else:
        monkeypatch.setenv(missing_name, value)

    def unexpected_token(*args, **kwargs):
        pytest.fail("token request must not happen when credentials are invalid")

    monkeypatch.setattr(salesforce, "_request_token", unexpected_token)
    with pytest.raises(RuntimeError, match=missing_name):
        salesforce.fetch(lambda _: [])


def test_fetch_follows_all_pages_verbatim(credentials, monkeypatch):
    calls = []
    pages = [
        {
            "done": False,
            "records": [{"Id": "first", "LastName": "One"}],
            "nextRecordsUrl": "/services/data/v60.0/query/01gABC-2000?cursor=a%2Fb",
        },
        {"done": True, "records": [{"Id": "second", "LastName": "Two"}]},
    ]

    monkeypatch.setattr(
        salesforce,
        "_request_token",
        lambda *args: {"access_token": "token", "instance_url": "https://instance.test/"},
    )

    def get_json(url, *, access_token, params=None):
        calls.append((url, access_token, params))
        return pages.pop(0)

    monkeypatch.setattr(salesforce, "_request_json", get_json)
    result = salesforce.fetch(lambda _: [])

    assert [row["data"]["external_id"] for row in result] == ["first", "second"]
    assert calls == [
        (
            "https://instance.test/services/data/v60.0/query/",
            "token",
            {"q": "SELECT Id, Name, FirstName, LastName, Email, Title, Account.Name FROM Contact"},
        ),
        (
            "https://instance.test/services/data/v60.0/query/01gABC-2000?cursor=a%2Fb",
            "token",
            None,
        ),
    ]


def test_mapping_value_error_skips_only_that_record_and_logs_identifier(credentials, monkeypatch, caplog):
    monkeypatch.setattr(
        salesforce,
        "_request_token",
        lambda *args: {"access_token": "token", "instance_url": "https://instance.test"},
    )
    monkeypatch.setattr(
        salesforce,
        "_request_json",
        lambda *args, **kwargs: {
            "done": True,
            "records": [{"Id": "bad"}, {"Id": "good", "LastName": "Person"}],
        },
    )
    original = salesforce.map_contact

    def map_with_one_bad_record(record):
        if record.get("Id") == "bad":
            raise ValueError("invalid contact")
        return original(record)

    monkeypatch.setattr(salesforce, "map_contact", map_with_one_bad_record)
    with caplog.at_level(logging.WARNING, logger=salesforce.__name__):
        result = salesforce.fetch(lambda _: [])

    assert [row["data"]["external_id"] for row in result] == ["good"]
    assert "bad" in caplog.text
    assert "invalid contact" in caplog.text


def test_invalid_token_and_pagination_responses_fail_clearly(credentials, monkeypatch):
    monkeypatch.setattr(salesforce, "_request_token", lambda *args: {"access_token": "token"})
    with pytest.raises(RuntimeError, match="instance_url"):
        salesforce.fetch(lambda _: [])

    monkeypatch.setattr(
        salesforce,
        "_request_token",
        lambda *args: {"access_token": "token", "instance_url": "https://instance.test"},
    )
    monkeypatch.setattr(
        salesforce,
        "_request_json",
        lambda *args, **kwargs: {
            "done": False,
            "records": [],
            "nextRecordsUrl": "https://attacker.example/steal-token",
        },
    )
    with pytest.raises(RuntimeError, match="nextRecordsUrl"):
        salesforce.fetch(lambda _: [])


def test_repeated_pagination_url_is_rejected(credentials, monkeypatch):
    monkeypatch.setattr(
        salesforce,
        "_request_token",
        lambda *args: {"access_token": "token", "instance_url": "https://instance.test"},
    )
    monkeypatch.setattr(
        salesforce,
        "_request_json",
        lambda *args, **kwargs: {
            "done": False,
            "records": [],
            "nextRecordsUrl": "/services/data/v60.0/query/repeat",
        },
    )
    with pytest.raises(RuntimeError, match="repeated nextRecordsUrl"):
        salesforce.fetch(lambda _: [])
