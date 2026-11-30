from src.integrations.salesforce import map_contact


class TestMapContact:
    def test_maps_all_contract_fields_and_preserves_unconsumed_fields(self):
        record = {
            "attributes": {"type": "Contact", "url": "/contacts/003"},
            "Id": "003ABC",
            "Name": "  Ada Lovelace  ",
            "FirstName": "Ignored",
            "LastName": "Name",
            "Email": "  ADA@Example.COM ",
            "Title": "Analyst",
            "Account": {"attributes": {"type": "Account"}, "Name": "Analytical Engines"},
            "Department": "Research",
            "Custom": {"attributes": {"url": "/metadata"}, "answer": 42},
        }

        assert map_contact(record) == {
            "provider_id": "salesforce",
            "external_id": "003ABC",
            "full_name": "Ada Lovelace",
            "primary_email": "ada@example.com",
            "job_title": "Analyst",
            "company_name": "Analytical Engines",
            "custom_fields": {
                "Department": "Research",
                "Custom": {"answer": 42},
            },
        }

    def test_derives_name_from_first_and_last_name_and_handles_nulls(self):
        assert map_contact({"FirstName": "  Grace ", "LastName": " Hopper  "}) == {
            "provider_id": "salesforce",
            "external_id": None,
            "full_name": "Grace Hopper",
            "primary_email": None,
            "job_title": None,
            "company_name": None,
            "custom_fields": {},
        }

    def test_missing_and_blank_values_use_contract_defaults(self):
        result = map_contact(
            {
                "Name": " \t ",
                "FirstName": None,
                "LastName": "",
                "Email": "  ",
                "Title": "",
                "Account": {"Name": "  "},
            }
        )

        assert result["full_name"] == ""
        assert result["primary_email"] is None
        assert result["job_title"] is None
        assert result["company_name"] is None
        assert result["custom_fields"] == {}

    def test_nested_attributes_metadata_is_removed_from_custom_values(self):
        payload = {
            "metadata_attributes": "ordinary data",
            "Extra": {
                "attributes": {"type": "Nested"},
                "values": [
                    {"attributes": {"url": "/nested"}, "value": "kept"},
                    "plain",
                ],
            },
        }

        result = map_contact(payload)

        assert result["custom_fields"] == {
            "metadata_attributes": "ordinary data",
            "Extra": {"values": [{"value": "kept"}, "plain"]},
        }
        # Sanitizing custom fields must not mutate the provider's record.
        assert "attributes" in payload["Extra"]
        assert "attributes" in payload["Extra"]["values"][0]

    def test_malformed_record_content_never_raises(self):
        assert map_contact(None) == {
            "provider_id": "salesforce",
            "external_id": None,
            "full_name": "",
            "primary_email": None,
            "job_title": None,
            "company_name": None,
            "custom_fields": {},
        }

        result = map_contact(
            {
                "Id": {"unexpected": "object"},
                "Name": ["not", "a", "string"],
                "FirstName": 7,
                "LastName": True,
                "Email": 12,
                "Title": [],
                "Account": "not an object",
                "Extra": {"attributes": "metadata", "value": 1},
            }
        )
        assert result == {
            "provider_id": "salesforce",
            "external_id": {"unexpected": "object"},
            "full_name": "",
            "primary_email": None,
            "job_title": None,
            "company_name": None,
            "custom_fields": {"Extra": {"value": 1}},
        }
