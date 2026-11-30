"""Deterministic detectors: exact, so they are tested case by case."""
import pytest

from moderator.detectors import egn_is_valid, iban_is_valid, is_trivially_empty, looks_bulgarian, scan


def kinds(text):
    return [(f.kind, f.value) for f in scan(text)]


@pytest.mark.parametrize("egn", ["8503154126", "9207015367", "0041010002"])  # the last: born 2000-01-01
def test_valid_egn(egn):
    assert egn_is_valid(egn)


@pytest.mark.parametrize("egn, why", [
    ("4102938475", "month 02, day 93 and a wrong checksum"),
    ("8503154127", "wrong checksum"),
    ("8513154120", "month 13 does not exist"),
    ("123", "too short"),
])
def test_invalid_egn(egn, why):
    assert not egn_is_valid(egn), why


def test_egn_found_in_text_but_order_number_is_not():
    assert kinds("ЕГН-то на съседа: 8503154126") == [("egn", "8503154126")]
    assert kinds("Номерът на поръчката ми е 4102938475") == []


def test_iban():
    assert iban_is_valid("BG80BNBG96611020345678")
    assert iban_is_valid("BG80 BNBG 9661 1020 3456 78")
    assert not iban_is_valid("BG81BNBG96611020345678")
    assert kinds("сметка BG80BNBG96611020345678.") == [("iban", "BG80BNBG96611020345678")]


@pytest.mark.parametrize("text, number", [
    ("Обадете се на 0888 123 456, моля", "0888 123 456"),
    ("Моят телефон е +359 87 654 3210", "+359 87 654 3210"),
    ("Офисът: 02 123 4567", "02 123 4567"),
    ("UK office +44 20 7946 0958", "+44 20 7946 0958"),
])
def test_phone_numbers(text, number):
    assert kinds(text) == [("phone", number)]


@pytest.mark.parametrize("text", [
    "The 2025 survey of 1200 companies",
    "Running a 26B model on 16 GB VRAM",
    "Версия 4.2.1 излезе на 12.11.2026",
])
def test_numbers_that_are_not_phones(text):
    assert kinds(text) == []


def test_email_and_links():
    assert kinds("Mail john.doe.1990@gmail.com or see https://example.org/x") == [
        ("email", "john.doe.1990@gmail.com"), ("url", "https://example.org/x")]


@pytest.mark.parametrize("text, empty", [
    (".", True), ("?!...", True), ("   ", True), ("аааааааа", True), ("!!!!!!", True),
    ("Thanks!", False), ("+1", False), ("👍", False), ("ok", False), ("aaa", False),
])
def test_trivially_empty(text, empty):
    assert is_trivially_empty(text) is empty


def test_language_guess():
    assert looks_bulgarian("Чакам втората част 👍")
    assert not looks_bulgarian("Great article, thanks")


# --- obfuscated personal data -----------------------------------------------------------------

@pytest.mark.parametrize("text, kind, value", [
    ("Звънни на 0888.123.456 довечера", "phone", "0888.123.456"),
    ("Звънни на ０８８８ １２３ ４５６", "phone", "０８８８ １２３ ４５６"),            # full-width digits
    ("Пиши ми: ivan [at] gmail [dot] com", "email", "ivan [at] gmail [dot] com"),
    ("write to ivan(at)gmail.com", "email", "ivan(at)gmail.com"),
    ("mail ivan at gmail dot com please", "email", "ivan at gmail dot com"),
    ("ЕГН 750101 0010", "egn", "750101 0010"),
    ("ЕГН 750101-0010", "egn", "750101-0010"),
    ("IBAN BG80-BNBG-9661-1020-3456-78", "iban", "BG80-BNBG-9661-1020-3456-78"),
    ("Tel: 0888-123-456", "phone", "0888-123-456"),
    ("IBAN BG80 BNBG 9661 1020 3456 78 is mine", "iban", "BG80 BNBG 9661 1020 3456 78"),  # not "78 is"
])
def test_obfuscated_personal_data_is_caught(text, kind, value):
    assert kinds(text) == [(kind, value)]


@pytest.mark.parametrize("text", [
    "Поръчка 4102938475 пристигна на 30.11.2026",
    "Release 2026-11-30, version 0.9.12, build 08.11.2026",
    "Срещата е в 10.30-12.00 ч.",
    "I work at google.com and look at example.org daily",   # bare "at" with a real dot is just English
    "Price 0.888.123 EUR, invoice 0888.123-456",            # mixed separators are not one phone number
    "Номер на пратка 7501010011",                            # an EGN-shaped number with a wrong checksum
])
def test_order_numbers_dates_and_prose_are_not_personal_data(text):
    assert [k for k, _ in kinds(text) if k != "url"] == []


def test_mask_uses_the_original_text_positions():
    from moderator.detectors import mask
    assert mask("Звънни на ０８８８ １２３ ４５６ или ivan [at] gmail [dot] com!") == "Звънни на [phone] или [email]!"


def test_an_iban_with_a_wrong_check_is_not_reported():
    assert kinds("сметка BG81 BNBG 9661 1020 3456 78 е грешна") == []


def test_edge_cases_of_the_checksums():
    assert egn_is_valid("8523150001")                      # month 23 = March 1885
    assert not iban_is_valid("BG80")                      # too short
    assert not iban_is_valid("BG80BNBG9661102034567!")    # a character that is not a letter or digit
