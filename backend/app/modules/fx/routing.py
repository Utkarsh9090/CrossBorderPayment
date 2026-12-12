from decimal import Decimal
from typing import Literal

from app.models.payment import FXQuote

RoutingStrategy = Literal["cheapest", "fastest", "balanced"]


def rank_quotes(quotes: list[FXQuote], strategy: RoutingStrategy = "balanced") -> list[tuple[FXQuote, str]]:
    if not quotes:
        return []

    if strategy == "cheapest":
        ordered = sorted(quotes, key=lambda q: (q.total_cost_minor, q.estimated_arrival_hours))
        return [
            (
                q,
                "Lowest total cost in INR" if idx == 0 else "Higher total cost",
            )
            for idx, q in enumerate(ordered)
        ]

    if strategy == "fastest":
        ordered = sorted(quotes, key=lambda q: (q.estimated_arrival_hours, q.total_cost_minor))
        return [
            (
                q,
                "Fastest estimated delivery" if idx == 0 else "Slower delivery corridor",
            )
            for idx, q in enumerate(ordered)
        ]

    # Balanced: normalize cost and speed into a weighted score
    min_cost = min(q.total_cost_minor for q in quotes)
    max_cost = max(q.total_cost_minor for q in quotes)
    min_hours = min(q.estimated_arrival_hours for q in quotes)
    max_hours = max(q.estimated_arrival_hours for q in quotes)

    cost_span = Decimal(max(max_cost - min_cost, 1))
    hour_span = Decimal(max(max_hours - min_hours, 1))

    def _score(q: FXQuote) -> Decimal:
        cost_norm = Decimal(q.total_cost_minor - min_cost) / cost_span
        hour_norm = Decimal(q.estimated_arrival_hours - min_hours) / hour_span
        return Decimal("0.60") * cost_norm + Decimal("0.40") * hour_norm

    ordered = sorted(quotes, key=_score)
    return [
        (
            q,
            "Best cost-vs-speed balance" if idx == 0 else "Alternative route",
        )
        for idx, q in enumerate(ordered)
    ]
