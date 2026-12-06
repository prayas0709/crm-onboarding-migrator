import pytest
from migrator.transform import phone_e164, money, date_iso, person_name, transform_row


@pytest.mark.parametrize("raw,country,want", [
    ("(415) 555-0134", "US", "+14155550134"), ("1 415 555 0134", "US", "+14155550134"), ("14155550134", "US", "+14155550134"),
    ("+44 563 387 5004", "GB", "+445633875004"), ("98765 43210", "IN", "+919876543210"), ("0091 98765 43210", "IN", "+919876543210"),
    ("555-CALL", "US", None), ("12345", "US", None), ("n/a", "US", None), ("", "US", None), ("98765 43210", "GB", None)])
def test_phone(raw, country, want):
    assert phone_e164(raw, country) == want


def test_money_and_dates():
    assert money("$1.2M") == "1200000" and money("450k") == "450000" and money("6,473,000") == "6473000"
    assert money("") is None and money("lots") is False
    assert date_iso("20/12/2017") == "2017-12-20" and date_iso("3 Mar 2019") == "2019-03-03" and date_iso("2019-03-03") == "2019-03-03"
    assert date_iso("00/00/0000") is False


def test_names():
    assert person_name("Costa, Ruby", "x@y.co")[:2] == ("Ruby", "Costa")
    assert person_name("Ruby Anne Costa", "x@y.co")[:2] == ("Ruby Anne", "Costa")
    assert person_name("", "ruby@y.co") == ("ruby", "", True)


def base(**kw):
    r = {"cust_id": "C1", "cust_name": "  Acme   Dental ", "contact_name": "Doe, Jane", "email": " JANE@Acme.Example ", "phone": "(415) 555-0134",
         "country": "USA", "status": "A", "created": "01/02/2020", "annual_rev": "$2M", "owner_code": "JM"}
    r.update(kw)
    return r


def test_clean_row_maps_everything():
    r = transform_row(base())
    assert r.valid and not r.warnings
    assert r.company == {"legacy_id": "C1", "name": "Acme Dental", "country": "US", "annualrevenue": "2000000", "domain": "acme.example"}
    assert r.contact["email"] == "jane@acme.example" and r.contact["lifecyclestage"] == "customer" and r.contact["legacy_created_date"] == "2020-02-01"


@pytest.mark.parametrize("email,code", [("", "missing_email"), ("jane at acme.example", "invalid_email"), ("a@@b.com", "invalid_email"), ("bob@example", "invalid_email")])
def test_bad_email_is_an_issue(email, code):
    r = transform_row(base(email=email))
    assert not r.valid and r.issues[0]["code"] == code


def test_bad_fields_are_warnings_not_failures():
    r = transform_row(base(phone="n/a", country="Narnia", status="", created="whenever"))
    assert r.valid
    assert {w["code"] for w in r.warnings} == {"bad_phone", "unknown_country", "blank_status", "bad_date"}
    assert "phone" not in r.contact and "country" not in r.contact and r.contact["lifecyclestage"] == "lead"


def test_free_mail_domain_not_used_as_company_domain():
    assert "domain" not in transform_row(base(email="jane@gmail.com")).company
