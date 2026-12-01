from src.integrations.dynamics import map_contact


class TestMapContact:
    def test_maps_fields_and_filters_odata_metadata(self):
        source = {
            "contactid": "contact-123",
            "fullname": "  Ada Lovelace  ",
            "firstname": "Ignored",
            "lastname": "Name",
            "emailaddress1": "  ADA@EXAMPLE.COM ",
            "jobtitle": "  Engineer  ",
            "parentcustomerid_account": {"name": "  Analytical Engines  "},
            "custom_value": {"keep": True},
            "@odata.etag": "W/\"42\"",
            "custom@OData.Community.Display.V1.FormattedValue": "hidden",
        }

        result = map_contact(source)

        assert result == {
            "provider_id": "dynamics",
            "external_id": "contact-123",
            "full_name": "Ada Lovelace",
            "primary_email": "ada@example.com",
            "job_title": "  Engineer  ",
            "company_name": "Analytical Engines",
            "custom_fields": {"custom_value": {"keep": True}},
        }
        assert set(result) == {
            "provider_id",
            "external_id",
            "full_name",
            "primary_email",
            "job_title",
            "company_name",
            "custom_fields",
        }

    def test_derives_name_from_first_and_last_and_handles_missing_values(self):
        result = map_contact({"firstname": "  Grace ", "lastname": " Hopper  "})

        assert result["full_name"] == "Grace Hopper"
        assert result["external_id"] is None
        assert result["primary_email"] is None
        assert result["job_title"] is None
        assert result["company_name"] is None
        assert result["custom_fields"] == {}

    def test_empty_and_non_string_values_are_tolerated(self):
        result = map_contact(
            {
                "fullname": "  ",
                "firstname": None,
                "lastname": 7,
                "emailaddress1": 123,
                "jobtitle": "   ",
                "parentcustomerid_account": {"name": "  "},
                "other": None,
            }
        )

        assert result["full_name"] == ""
        assert result["primary_email"] is None
        assert result["job_title"] is None
        assert result["company_name"] is None
        assert result["custom_fields"] == {"other": None}

    def test_non_object_and_malformed_nested_account_are_safe(self):
        assert map_contact(None)["full_name"] == ""
        result = map_contact(
            {"parentcustomerid_account": "not-an-object", "contactid": None}
        )
        assert result["company_name"] is None
        assert result["external_id"] is None

    def test_email_is_trimmed_and_lowercased_without_validation(self):
        result = map_contact({"emailaddress1": "  NOT AN EMAIL  "})
        assert result["primary_email"] == "not an email"
        assert map_contact({"emailaddress1": "  "})["primary_email"] is None
