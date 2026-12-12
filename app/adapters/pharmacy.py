"""Pharmacy partner behind an interface. Only the DEMO partner exists: no real pharmacy name, no real order, no money moves."""

from dataclasses import dataclass
from typing import Protocol

PARTNER = "DEMO"
AMOUNT_PLACEHOLDER = "Rs --.-- (demo)"
DEMO_LABEL = "DEMO ORDER"


@dataclass(frozen=True)
class OrderReceipt:
    reference: str
    partner: str
    amount: str
    status: str  # placed | delivered | failed


class PharmacyAdapter(Protocol):
    def place_order(self, medicine: str, qty: float) -> OrderReceipt: ...

    def order_status(self, reference: str) -> str: ...


class MockPartner:
    """Always partner 'DEMO'. Placing succeeds at once; the amount is a placeholder, never a price."""

    partner = PARTNER

    def __init__(self) -> None:
        self._placed: dict[str, str] = {}

    def place_order(self, medicine: str, qty: float) -> OrderReceipt:
        reference = f"DEMO-{len(self._placed) + 1:04d}"
        self._placed[reference] = "placed"
        return OrderReceipt(reference=reference, partner=PARTNER, amount=AMOUNT_PLACEHOLDER, status="placed")

    def order_status(self, reference: str) -> str:
        return self._placed.get(reference, "unknown")


def default_adapter() -> PharmacyAdapter:
    return MockPartner()
