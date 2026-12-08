"""Immutable versioned ETRM trade ledger with soft-cancel, novation, allocation & as-of replay."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class PricingFormula:
    """Floating/indexed pricing specification (e.g. ``TTF_M1 + 0.35 EUR/MWh``)."""

    index_hub: str
    index_product: str
    spread: Decimal = Decimal("0")
    multiplier: Decimal = Decimal("1")
    currency: str = "EUR"


@dataclass(frozen=True)
class OptionTerms:
    """Option contract fields absent from flat-price swap/forward records."""

    call_put: str  # "CALL" | "PUT"
    strike: Decimal
    expiry_date: date
    exercise_style: str = "EUROPEAN"  # "EUROPEAN" | "AMERICAN" | "DAILY_SWING"
    premium: Decimal = Decimal("0")
    premium_currency: str = "EUR"


@dataclass(frozen=True)
class TradeVersion:
    """One immutable version of an ETRM trade."""

    trade_id: str
    version: int
    status: str  # "ACTIVE" | "AMENDED" | "CANCELLED" | "NOVATED"
    book_id: str
    counterparty: str
    hub: str
    instrument: str  # "forward" | "future" | "swap" | "physical" | "option"
    side: str  # "BUY" | "SELL"
    delivery_start: date
    delivery_end: date
    volume_mwh: Decimal
    currency: str
    recorded_at_utc: datetime
    fixed_price: Decimal | None = None
    pricing_formula: PricingFormula | None = None
    option_terms: OptionTerms | None = None
    is_internal_transfer: bool = False
    parent_trade_id: str | None = None
    novated_from_trade_id: str | None = None
    uti: str | None = None
    reporting_lei: str | None = None
    counterparty_lei: str | None = None
    acer_code: str | None = None
    delivery_point_eic: str | None = None
    venue_mic: str | None = None
    ccp_id: str | None = None
    cancelled_at_utc: datetime | None = None


class TradeLedger:
    """Append-only trade ledger preserving full amendment history and point-in-time replay."""

    def __init__(self) -> None:
        self._versions: dict[str, list[TradeVersion]] = {}

    def book_internal_transfer(
        self,
        *,
        transfer_id: str,
        from_book_id: str,
        to_book_id: str,
        hub: str,
        delivery_start: date,
        delivery_end: date,
        volume_mwh: Decimal,
        transfer_price: Decimal,
        currency: str,
        recorded_at_utc: datetime,
        instrument: str = "physical",
    ) -> tuple[TradeVersion, TradeVersion]:
        """Book an atomic cross-book internal transfer (e.g. LNG regas -> TTF pipe book).

        Creates paired SELL (from_book) and BUY (to_book) mirror legs linked by
        ``parent_trade_id=transfer_id`` with ``is_internal_transfer=True``, ensuring
        zero net firm-level market exposure while tracking book-level P&L accurately.
        """

        if from_book_id == to_book_id:
            raise ValueError("Internal transfer requires distinct from_book_id and to_book_id")
        sell_leg = self.book(
            TradeVersion(
                trade_id=f"{transfer_id}-SELL",
                version=1,
                status="ACTIVE",
                book_id=from_book_id,
                counterparty=f"INTERNAL:{to_book_id}",
                hub=hub,
                instrument=instrument,
                side="SELL",
                delivery_start=delivery_start,
                delivery_end=delivery_end,
                volume_mwh=volume_mwh,
                currency=currency,
                recorded_at_utc=recorded_at_utc,
                fixed_price=transfer_price,
                is_internal_transfer=True,
                parent_trade_id=transfer_id,
            )
        )
        buy_leg = self.book(
            TradeVersion(
                trade_id=f"{transfer_id}-BUY",
                version=1,
                status="ACTIVE",
                book_id=to_book_id,
                counterparty=f"INTERNAL:{from_book_id}",
                hub=hub,
                instrument=instrument,
                side="BUY",
                delivery_start=delivery_start,
                delivery_end=delivery_end,
                volume_mwh=volume_mwh,
                currency=currency,
                recorded_at_utc=recorded_at_utc,
                fixed_price=transfer_price,
                is_internal_transfer=True,
                parent_trade_id=transfer_id,
            )
        )
        return sell_leg, buy_leg

    def book(self, trade: TradeVersion) -> TradeVersion:
        if trade.trade_id in self._versions:
            raise ValueError(f"Trade {trade.trade_id!r} already exists; use amend()")
        if trade.fixed_price is None and trade.pricing_formula is None:
            raise ValueError("Trade must specify fixed_price or pricing_formula")
        stored = replace(trade, version=1, status="ACTIVE")
        self._versions[trade.trade_id] = [stored]
        return stored

    def amend(
        self,
        trade_id: str,
        *,
        recorded_at_utc: datetime,
        **changes: object,
    ) -> TradeVersion:
        history = self._versions.get(trade_id)
        if not history:
            raise KeyError(f"Unknown trade_id: {trade_id}")
        latest = history[-1]
        if latest.status == "CANCELLED":
            raise ValueError(f"Cannot amend cancelled trade {trade_id!r}")
        amended = replace(
            latest,
            version=latest.version + 1,
            status="AMENDED",
            recorded_at_utc=recorded_at_utc,
            **changes,
        )
        history.append(amended)
        return amended

    def cancel(self, trade_id: str, *, cancelled_at_utc: datetime) -> TradeVersion:
        """Soft-cancel a trade so historical as-of replay & audit remain intact."""

        history = self._versions.get(trade_id)
        if not history:
            raise KeyError(f"Unknown trade_id: {trade_id}")
        latest = history[-1]
        cancelled = replace(
            latest,
            version=latest.version + 1,
            status="CANCELLED",
            recorded_at_utc=cancelled_at_utc,
            cancelled_at_utc=cancelled_at_utc,
        )
        history.append(cancelled)
        return cancelled

    def novate(
        self,
        trade_id: str,
        *,
        new_trade_id: str,
        new_counterparty: str,
        effective_at_utc: datetime,
    ) -> TradeVersion:
        """Novate a trade to a new counterparty, soft-closing the original trade."""

        history = self._versions.get(trade_id)
        if not history:
            raise KeyError(f"Unknown trade_id: {trade_id}")
        latest = history[-1]
        history.append(
            replace(
                latest,
                version=latest.version + 1,
                status="NOVATED",
                recorded_at_utc=effective_at_utc,
            )
        )
        novated = replace(
            latest,
            trade_id=new_trade_id,
            version=1,
            status="ACTIVE",
            counterparty=new_counterparty,
            recorded_at_utc=effective_at_utc,
            novated_from_trade_id=trade_id,
        )
        self._versions[new_trade_id] = [novated]
        return novated

    def allocate(
        self,
        parent_trade_id: str,
        *,
        allocations: list[tuple[str, str, Decimal]],
        recorded_at_utc: datetime,
    ) -> list[TradeVersion]:
        """Split a block trade across books (``[(child_id, book_id, volume_mwh), ...]``)."""

        history = self._versions.get(parent_trade_id)
        if not history:
            raise KeyError(f"Unknown parent trade_id: {parent_trade_id}")
        parent = history[-1]
        total = sum((vol for _, _, vol in allocations), Decimal("0"))
        if total != parent.volume_mwh:
            raise ValueError(f"Allocation sum {total} MWh != parent volume {parent.volume_mwh} MWh")
        children: list[TradeVersion] = []
        for child_id, book_id, volume in allocations:
            child = replace(
                parent,
                trade_id=child_id,
                version=1,
                status="ACTIVE",
                book_id=book_id,
                volume_mwh=volume,
                parent_trade_id=parent_trade_id,
                recorded_at_utc=recorded_at_utc,
            )
            self._versions[child_id] = [child]
            children.append(child)
        return children

    def as_of(self, instant: datetime, *, include_cancelled: bool = False) -> list[TradeVersion]:
        """Point-in-time snapshot of all trades known at ``instant``."""

        cutoff = instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant.astimezone(UTC)
        out: list[TradeVersion] = []
        for history in self._versions.values():
            eligible = [
                v
                for v in history
                if (
                    v.recorded_at_utc.replace(tzinfo=UTC)
                    if v.recorded_at_utc.tzinfo is None
                    else v.recorded_at_utc.astimezone(UTC)
                )
                <= cutoff
            ]
            if not eligible:
                continue
            latest = eligible[-1]
            if not include_cancelled and latest.status in {"CANCELLED", "NOVATED"}:
                continue
            out.append(latest)
        return out
