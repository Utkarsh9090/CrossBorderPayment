from typing import Protocol


class SanctionsProvider(Protocol):
    def screen(self, vendor_name: str, country: str) -> tuple[str, str]: ...


SANCTIONED_COUNTRIES = {"KP", "IR", "SY", "CU"}
SANCTIONED_ENTITIES = {
    "blocked trading co",
    "sanctioned holdings",
    "ofac test entity",
    "redstar embargo ltd",
}
WATCHLIST_KEYWORDS = ("watchlist", "pep", "shell", "offshore test")


class MockSanctionsProvider:
    def screen(self, vendor_name: str, country: str) -> tuple[str, str]:
        c = country.strip().upper()
        n = vendor_name.strip().lower()
        if c in SANCTIONED_COUNTRIES:
            return "fail", f"Destination country '{c}' is on the sanctions blocklist"
        if n in SANCTIONED_ENTITIES:
            return "fail", f"Vendor '{vendor_name}' matched sanctioned entity list"
        if any(kw in n for kw in WATCHLIST_KEYWORDS):
            return "warn", f"Vendor '{vendor_name}' matched watchlist keyword; manual review required"
        return "pass", "No sanctions or watchlist matches found"


def get_sanctions_provider() -> SanctionsProvider:
    return MockSanctionsProvider()
