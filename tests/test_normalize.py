from datetime import datetime

import pytest

from lead_intake.normalize import (
    clean_message,
    format_name,
    normalize_email,
    normalize_phone,
    normalize_values,
    parse_budget,
    parse_timestamp,
    source_key,
)

FORMATS = ["%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M:%S"]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("  marcus   reyes ", "Marcus Reyes"),
        ("HANNAH O'CONNOR", "Hannah O'Connor"),
        ("anna-marie smith", "Anna-Marie Smith"),
        ("LUCAS VAN DER BERG", "Lucas van der Berg"),
        ("mason mcdonald", "Mason McDonald"),
        ("DeShawn McKay", "DeShawn McKay"),  # mixed case is kept as typed
        ("", ""),
    ],
)
def test_format_name(raw, expected):
    assert format_name(raw) == expected


@pytest.mark.parametrize(
    "raw, expected, ok",
    [
        ("  MARCUS.REYES@EXAMPLE.COM ", "marcus.reyes@example.com", True),
        ("mailto:Grace.Liu@Example.com", "grace.liu@example.com", True),
        ("first+tag@sub.example.com", "first+tag@sub.example.com", True),
        ("daniel.kim@example", "daniel.kim@example", False),
        ("chloe.adams@@example.com", "chloe.adams@@example.com", False),
        ("jack.turner at example.com", "jack.turneratexample.com", False),
        ("a..b@example.com", "a..b@example.com", False),
        ("", "", False),
    ],
)
def test_normalize_email(raw, expected, ok):
    assert normalize_email(raw) == (expected, ok)


@pytest.mark.parametrize(
    "raw, expected, ok",
    [
        ("(312) 555-0101", "+1 (312) 555-0101", True),
        ("312.555.0103", "+1 (312) 555-0103", True),
        ("7735550107", "+1 (773) 555-0107", True),
        ("+1 646 555 0105", "+1 (646) 555-0105", True),
        ("1-312-555-0110", "+1 (312) 555-0110", True),
        ("(773) 555-0106 x12", "+1 (773) 555-0106 ext. 12", True),
        ("+44 20 7946 0958", "+442079460958", True),
        ("", "", True),
        ("555-0104", "555-0104", False),
        ("12345", "12345", False),
    ],
)
def test_normalize_phone(raw, expected, ok):
    assert normalize_phone(raw, "1") == (expected, ok)


@pytest.mark.parametrize(
    "raw, amount, ok",
    [
        ("$18,000", 18000, True),
        ("2500", 2500, True),
        ("$12k", 12000, True),
        ("5k-8k", 8000, True),
        ("$35,000 - $45,000", 45000, True),
        ("around $6,500", 6500, True),
        ("$25k+", 25000, True),
        ("4000 USD", 4000, True),
        ("TBD", None, True),
        ("not sure", None, True),
        ("", None, True),
        ("depends on the quote", None, False),
    ],
)
def test_parse_budget(raw, amount, ok):
    assert parse_budget(raw) == (amount, ok)


def test_parse_timestamp_formats():
    assert parse_timestamp("2026-11-02 08:14:22", FORMATS) == datetime(2026, 11, 2, 8, 14, 22)
    assert parse_timestamp("11/12/2026 9:05:41", FORMATS) == datetime(2026, 11, 12, 9, 5, 41)
    assert parse_timestamp("2026-11-02T08:14:22+00:00", FORMATS) == datetime(2026, 11, 2, 8, 14, 22)
    assert parse_timestamp("not-a-date", FORMATS) is None


def test_clean_message_keeps_paragraphs():
    raw = "  Commercial kitchen   refresh.\r\nNeed a quote.\n\n\n\n Evenings ok.  \n\n"
    assert clean_message(raw) == "Commercial kitchen refresh.\nNeed a quote.\n\nEvenings ok."


def test_normalize_values_collects_review_reasons():
    n = normalize_values(
        {"submitted_at": "not-a-date", "name": "", "email": "bad@", "phone": "12", "budget": "lots", "message": ""},
        FORMATS,
        "1",
    )
    assert n.review_reasons == ["unreadable timestamp 'not-a-date'", "missing name", "invalid email 'bad@'"]
    assert "phone not recognised '12'" in n.warnings
    assert "budget not understood 'lots'" in n.warnings
    assert "empty message" in n.warnings


def test_source_key_ignores_case_and_spacing_but_not_content():
    a = {"submitted_at": "2026-11-02 08:14:22", "email": "A@Example.com ", "name": "ann  lee", "message": "Hi"}
    b = {"submitted_at": "2026-11-02 08:14:22", "email": "a@example.com", "name": "Ann Lee", "message": "hi"}
    c = dict(b, message="Different")
    assert source_key(a) == source_key(b)
    assert source_key(b) != source_key(c)
