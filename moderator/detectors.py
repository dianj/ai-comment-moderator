"""Deterministic detectors: personal data and content-free text.

These run before the LLM. They are exact, instant and unit-tested, so the clear cases
(a valid EGN, an IBAN, a phone number) never depend on a model's judgement.
Checksums keep false positives down: an order number that merely has 10 digits is not an EGN.
Text is matched after NFKC normalisation (full-width digits, "＠"), with one consistent separator inside a number and
the "[at]" / "[dot]" spellings of an email address; findings always point back into the original text.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Finding:
    kind: str    # "egn" | "iban" | "phone" | "email" | "url"
    value: str
    start: int
    end: int


PII_KINDS = ("egn", "iban", "phone", "email")

# --- EGN (Bulgarian personal number): YYMMDD + 3 digits + checksum ---------------------------

_EGN_WEIGHTS = (2, 4, 8, 5, 10, 9, 7, 3, 6)
_EGN = re.compile(r"(?<!\d)\d{6}[ -]?\d{4}(?!\d)")    # 7501010010, 750101 0010, 750101-0010


def egn_is_valid(egn: str) -> bool:
    if len(egn) != 10 or not egn.isdigit():
        return False
    year, month, day = int(egn[0:2]), int(egn[2:4]), int(egn[4:6])
    if 1 <= month <= 12:
        year += 1900
    elif 21 <= month <= 32:
        year, month = year + 1800, month - 20
    elif 41 <= month <= 52:
        year, month = year + 2000, month - 40
    else:
        return False
    try:
        date(year, month, day)
    except ValueError:
        return False
    check = sum(int(d) * w for d, w in zip(egn[:9], _EGN_WEIGHTS, strict=True)) % 11
    return int(egn[9]) == (0 if check == 10 else check)


# --- IBAN: country code + check digits, verified with ISO 7064 mod 97 -------------------------

_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]){11,30}\b", re.IGNORECASE)


def iban_is_valid(iban: str) -> bool:
    s = iban.replace(" ", "").replace("-", "").upper()
    if not 15 <= len(s) <= 34 or not s[:2].isalpha():
        return False
    rearranged = s[4:] + s[:4]
    try:
        number = int("".join(str(int(c, 36)) for c in rearranged))
    except ValueError:
        return False
    return number % 97 == 1


# --- phone numbers: Bulgarian formats and international +CC numbers ---------------------------

_PHONE = re.compile(
    r"(?<![\w+.])(?:"
    r"(?:\+|00)359[\s.-]?\d(?:[\s.-]?\d){7,8}"     # +359 87 654 3210, 00359 2 123 4567
    r"|0[2-9](?:[\s.-]?\d){7,8}"                    # 0888 123 456, 0888.123.456, 02 123 4567
    r"|\+(?!359)[1-9]\d{0,2}(?:[\s.-]?\d){6,12}"    # other countries: +44 20 7946 0958
    r")(?![\w])"
)


def _one_separator(number: str) -> bool:
    """0888 123 456 and 0888.123.456 are phone numbers; 0888.123-456 mixes separators (an invoice or a range)."""
    body = re.sub(r"^(?:\+|00)\d{1,3}\s?", "", number)
    return len({" " if ch.isspace() else ch for ch in body if not ch.isdigit()}) <= 1

# --- email and links ----------------------------------------------------------------------------

_AT = r"\s*[\[({]\s*at\s*[\])}]\s*"      # [at] (at) {at}
_DOT = r"\s*[\[({]\s*dot\s*[\])}]\s*"    # [dot] (dot) {dot}
_EMAIL = re.compile(
    rf"\b[\w.+-]+(?:@|{_AT})(?:[\w-]+(?:\.|{_DOT}))+[a-z]{{2,}}\b"
    # a bare " at " only with a spelled-out dot: "ivan at gmail dot com", but not "I work at google.com"
    rf"|\b[\w.+-]+\s+at\s+(?:[\w-]+(?:\s+dot\s+|{_DOT}))+[a-z]{{2,}}\b",
    re.IGNORECASE)
_URL = re.compile(r"\b(?:https?://|www\.)[^\s<>\"']+", re.IGNORECASE)


def normalise(text: str) -> tuple[str, list[int]]:
    """NFKC, one character at a time ("０８８８" -> "0888", "＠" -> "@"), and for every character of the result the
    index of the character in `text` it came from, so a match can be mapped back to the original."""
    out, origin = [], []
    for i, ch in enumerate(text):
        n = unicodedata.normalize("NFKC", ch)
        out.append(n)
        origin.extend([i] * len(n))
    return "".join(out), origin


def _valid_iban_prefix(candidate: str) -> int:
    """Length of the longest valid IBAN at the start of `candidate` (a match can run into the next word), or 0."""
    for end in range(len(candidate), 14, -1):
        if candidate[end - 1].isalnum() and (end == len(candidate) or not candidate[end].isalnum()) \
                and iban_is_valid(candidate[:end]):
            return end
    return 0


def scan(text: str) -> list[Finding]:
    """All personal data and links in `text`. Overlapping matches keep the most specific kind."""
    norm, origin = normalise(text)
    spans: list[tuple[str, int, int]] = []

    def add(kind, start, end):
        if not any(start < e and s < end for _, s, e in spans):
            spans.append((kind, start, end))

    for m in _EMAIL.finditer(norm):
        add("email", m.start(), m.end())
    for m in _URL.finditer(norm):
        add("url", m.start(), m.end())
    for m in _IBAN.finditer(norm):
        if length := _valid_iban_prefix(m.group()):
            add("iban", m.start(), m.start() + length)
    for m in _EGN.finditer(norm):
        if egn_is_valid(re.sub(r"[ -]", "", m.group())):
            add("egn", m.start(), m.end())
    for m in _PHONE.finditer(norm):
        if _one_separator(m.group()):
            add("phone", m.start(), m.end())

    found = []
    for kind, s, e in spans:
        start, end = origin[s], origin[e - 1] + 1
        found.append(Finding(kind, text[start:end], start, end))
    return sorted(found, key=lambda f: f.start)


def personal_data(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.kind in PII_KINDS]


def mask(text: str) -> str:
    """`text` with every piece of personal data replaced by its kind ("[phone]"), for logs and the audit trail."""
    for f in reversed(personal_data(scan(text))):
        text = f"{text[:f.start]}[{f.kind}]{text[f.end:]}"
    return text


# --- content-free text --------------------------------------------------------------------------

def is_trivially_empty(text: str) -> bool:
    """Only punctuation/spaces (".", "?!", "---") or one character repeated ("аааааа").

    Emoji are symbols, not punctuation, so a lone 👍 is left to the model as a real reaction.
    """
    stripped = "".join(ch for ch in text if not ch.isspace())
    if not stripped:
        return True
    if all(unicodedata.category(ch).startswith("P") for ch in stripped):
        return True
    return len(stripped) >= 4 and len(set(stripped.lower())) == 1


def looks_bulgarian(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return bool(letters) and sum("Ѐ" <= ch <= "ӿ" for ch in letters) / len(letters) > 0.3
