"""Exact-Decimal EOD position & valuation reconciliation between EurogasNexus Core and ETRM."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class PositionRow:
    book_id: str
    hub: str
    delivery_month: str  # YYYY-MM
    net_mwh: Decimal
    mtm_eur: Decimal | None = None


@dataclass(frozen=True)
class PositionBreak:
    book_id: str
    hub: str
    delivery_month: str
    core_mwh: Decimal
    etrm_mwh: Decimal
    diff_mwh: Decimal
    core_mtm_eur: Decimal | None
    etrm_mtm_eur: Decimal | None
    diff_mtm_eur: Decimal | None
    reason: str


def reconcile_positions(
    core_rows: Sequence[PositionRow],
    etrm_rows: Sequence[PositionRow],
    *,
    volume_tolerance_mwh: Decimal = Decimal("0.01"),
    mtm_tolerance_eur: Decimal = Decimal("1.00"),
) -> list[PositionBreak]:
    """Compare Core-derived positions against official ETRM / external ETRM EOD positions."""

    core_map = {(r.book_id, r.hub.upper(), r.delivery_month): r for r in core_rows}
    etrm_map = {(r.book_id, r.hub.upper(), r.delivery_month): r for r in etrm_rows}
    keys = sorted(set(core_map) | set(etrm_map))

    breaks: list[PositionBreak] = []
    for key in keys:
        c = core_map.get(key)
        e = etrm_map.get(key)
        c_mwh = c.net_mwh if c else Decimal("0")
        e_mwh = e.net_mwh if e else Decimal("0")
        diff_mwh = c_mwh - e_mwh

        c_mtm = c.mtm_eur if c else None
        e_mtm = e.mtm_eur if e else None
        diff_mtm = (c_mtm - e_mtm) if (c_mtm is not None and e_mtm is not None) else None

        vol_mismatch = abs(diff_mwh) > volume_tolerance_mwh
        mtm_mismatch = diff_mtm is not None and abs(diff_mtm) > mtm_tolerance_eur

        if not vol_mismatch and not mtm_mismatch:
            continue
        if c is None:
            reason = "missing_in_core"
        elif e is None:
            reason = "missing_in_etrm"
        elif vol_mismatch and mtm_mismatch:
            reason = "volume_and_mtm_mismatch"
        elif vol_mismatch:
            reason = "volume_mismatch"
        else:
            reason = "mtm_mismatch"

        breaks.append(
            PositionBreak(
                book_id=key[0],
                hub=key[1],
                delivery_month=key[2],
                core_mwh=c_mwh,
                etrm_mwh=e_mwh,
                diff_mwh=diff_mwh,
                core_mtm_eur=c_mtm,
                etrm_mtm_eur=e_mtm,
                diff_mtm_eur=diff_mtm,
                reason=reason,
            )
        )
    return breaks
