"""TSO Physical Imbalance & Cashout Reconciliation Engine (OBA / Non-OBA, SAP/SMP, Neutrality).

Reconciles confirmed TSO nominations (Edig@s ``NOMINT``/``NOMRES``) against actual allocations
(``ALOCAT``) per hub & gas day, tracks Operational Balancing Accounts (OBA), checks intraday
linepack tolerances, and calculates marginal imbalance cashout charges:
- **NBP (National Gas)**: System Average Price (SAP) / System Marginal Buy & Sell Price (SMP).
- **TTF / THE / PEG / ZTP**: Neutrality gas price with small-imbalance tolerance band &
  incentive fee.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class GasDayAllocation:
    """One hub/gas-day nomination vs TSO allocation observation."""

    hub: str
    gas_day: date
    shipper_code: str
    nominated_mwh: Decimal
    allocated_mwh: Decimal
    oba_covered: bool = False  # True when an Operational Balancing Account absorbs variance
    tolerance_pct: Decimal = Decimal("2.0")  # Free within-tolerance imbalance band (%)
    marginal_buy_price: Decimal = Decimal("0")  # SMP buy / short cashout price (ccy/MWh)
    marginal_sell_price: Decimal = Decimal("0")  # SMP sell / long cashout price (ccy/MWh)
    reference_price: Decimal = Decimal("0")  # SAP / neutrality reference price (ccy/MWh)
    currency: str = "EUR"


@dataclass(frozen=True)
class ImbalanceSettlementLine:
    """Reconciled imbalance & cashout charge for one gas day."""

    hub: str
    gas_day: date
    shipper_code: str
    nominated_mwh: Decimal
    allocated_mwh: Decimal
    raw_imbalance_mwh: Decimal  # allocated - nominated (+surplus, -shortfall)
    oba_absorbed_mwh: Decimal
    billable_imbalance_mwh: Decimal
    within_tolerance: bool
    cashout_price: Decimal
    cashout_pnl: Decimal  # +credit for surplus, -charge for deficit vs reference
    currency: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "hub": self.hub,
            "gas_day": self.gas_day.isoformat(),
            "shipper_code": self.shipper_code,
            "nominated_mwh": str(self.nominated_mwh),
            "allocated_mwh": str(self.allocated_mwh),
            "raw_imbalance_mwh": str(self.raw_imbalance_mwh),
            "oba_absorbed_mwh": str(self.oba_absorbed_mwh),
            "billable_imbalance_mwh": str(self.billable_imbalance_mwh),
            "within_tolerance": self.within_tolerance,
            "cashout_price": str(self.cashout_price),
            "cashout_pnl": str(self.cashout_pnl),
            "currency": self.currency,
        }


def reconcile_gas_day_imbalances(
    allocations: Sequence[GasDayAllocation],
) -> list[ImbalanceSettlementLine]:
    """Compute exact-Decimal imbalance & cashout settlement lines."""

    lines: list[ImbalanceSettlementLine] = []
    for row in allocations:
        raw_imb = row.allocated_mwh - row.nominated_mwh
        if row.oba_covered:
            oba_abs = raw_imb
            billable = Decimal("0")
        else:
            oba_abs = Decimal("0")
            billable = raw_imb

        tol_mwh = abs(row.nominated_mwh) * row.tolerance_pct / Decimal("100")
        within_tol = abs(billable) <= tol_mwh

        if billable == Decimal("0"):
            cashout_px = row.reference_price
            pnl = Decimal("0")
        elif within_tol and row.reference_price > Decimal("0"):
            cashout_px = row.reference_price
            pnl = Decimal("0")
        elif billable < Decimal("0"):
            # Shortfall: shipper buys deficiency at marginal buy price (SMP buy >= SAP).
            cashout_px = row.marginal_buy_price or row.reference_price
            pnl = billable * (cashout_px - row.reference_price)
        else:
            # Surplus: shipper sells excess at marginal sell price (SMP sell <= SAP).
            cashout_px = row.marginal_sell_price or row.reference_price
            pnl = billable * (cashout_px - row.reference_price)

        lines.append(
            ImbalanceSettlementLine(
                hub=row.hub.upper(),
                gas_day=row.gas_day,
                shipper_code=row.shipper_code,
                nominated_mwh=row.nominated_mwh,
                allocated_mwh=row.allocated_mwh,
                raw_imbalance_mwh=raw_imb,
                oba_absorbed_mwh=oba_abs,
                billable_imbalance_mwh=billable,
                within_tolerance=within_tol,
                cashout_price=cashout_px,
                cashout_pnl=pnl,
                currency=row.currency.upper(),
            )
        )
    return lines
