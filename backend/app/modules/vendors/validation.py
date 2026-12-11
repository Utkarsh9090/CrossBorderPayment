import re

# Standard IBAN lengths by ISO 3166-1 alpha-2 country code
IBAN_LENGTHS: dict[str, int] = {
    "AT": 20,
    "BE": 16,
    "CH": 21,
    "DE": 22,
    "DK": 18,
    "ES": 24,
    "FI": 18,
    "FR": 27,
    "GB": 22,
    "IE": 22,
    "IT": 27,
    "LU": 20,
    "NL": 18,
    "NO": 15,
    "PL": 28,
    "PT": 25,
    "SE": 24,
    "AE": 23,
    "SG": 0,  # SG uses local bank + SWIFT, not IBAN
}

IBAN_COUNTRIES = {k for k, v in IBAN_LENGTHS.items() if v > 0}
SWIFT_PATTERN = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")


def normalize_account(value: str) -> str:
    return re.sub(r"[\s-]+", "", value.strip().upper())


def validate_iban(iban: str) -> tuple[bool, str]:
    cleaned = normalize_account(iban)
    if len(cleaned) < 5 or not cleaned.isalnum():
        return False, "IBAN must be alphanumeric and at least 5 characters"
    country = cleaned[:2]
    if not country.isalpha() or not cleaned[2:4].isdigit():
        return False, "IBAN must start with a 2-letter country code and 2 check digits"
    expected_len = IBAN_LENGTHS.get(country)
    if expected_len and len(cleaned) != expected_len:
        return False, f"IBAN for {country} must be {expected_len} characters (got {len(cleaned)})"

    rearranged = cleaned[4:] + cleaned[:4]
    numeric_str = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    if int(numeric_str) % 97 != 1:
        return False, "IBAN checksum (mod-97) failed"
    return True, "Valid IBAN"


def validate_swift_bic(bic: str) -> tuple[bool, str]:
    cleaned = normalize_account(bic)
    if not SWIFT_PATTERN.match(cleaned):
        return False, "SWIFT/BIC must be 8 or 11 alphanumeric characters (AAAA BB CC [DDD])"
    return True, "Valid SWIFT/BIC"


def validate_bank_details_for_country(
    *,
    country: str,
    iban_or_account: str,
    swift_bic: str,
) -> tuple[bool, str]:
    country_upper = country.strip().upper()
    cleaned_acct = normalize_account(iban_or_account)
    swift_ok, swift_msg = validate_swift_bic(swift_bic)
    if not swift_ok:
        return False, swift_msg

    if country_upper in IBAN_COUNTRIES:
        iban_ok, iban_msg = validate_iban(cleaned_acct)
        if not iban_ok:
            return False, iban_msg
        if cleaned_acct[:2] != country_upper:
            return False, f"IBAN country {cleaned_acct[:2]} does not match vendor country {country_upper}"
        return True, "Valid IBAN and SWIFT/BIC"

    # Non-IBAN countries (e.g., US, SG, IN, AU, CA)
    if len(cleaned_acct) < 6 or len(cleaned_acct) > 34 or not cleaned_acct.isalnum():
        return False, "Account number must be 6-34 alphanumeric characters"
    return True, f"Valid account and SWIFT/BIC for {country_upper}"
