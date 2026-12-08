"""Tests for REMIT/EFET metadata, internal book transfers, TSO imbalance cashout & handoff ack."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from eurogas_etrm.imbalance import GasDayAllocation, reconcile_gas_day_imbalances
from eurogas_etrm.ledger import TradeLedger, TradeVersion
from eurogas_etrm.reconciliation import (
    EOD_POSITIONS_CONTRACT_VERSION,
    build_handoff_ack,
)


def test_remit_fields_and_internal_transfer_zero_firm_net() -> None:
    ledger = TradeLedger()
    t0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
    ext = ledger.book(
        TradeVersion(
            trade_id="REMIT-1",
            version=1,
            status="ACTIVE",
            book_id="eu-pipe",
            counterparty="Shell",
            hub="TTF",
            instrument="forward",
            side="BUY",
            delivery_start=date(2027, 1, 1),
            delivery_end=date(2027, 1, 31),
            volume_mwh=Decimal("10000"),
            currency="EUR",
            recorded_at_utc=t0,
            fixed_price=Decimal("34.50"),
            uti="UTI-EU-2026-0001",
            reporting_lei="549300EUROGAS000001",
            counterparty_lei="549300SHELL00000002",
            acer_code="A0012345X.NL",
            delivery_point_eic="21Y000000000001A",
            venue_mic="NDEX",
            ccp_id="ICE_CLEAR_EUROPE",
        )
    )
    assert ext.acer_code == "A0012345X.NL"
    assert ext.delivery_point_eic == "21Y000000000001A"
    assert ext.ccp_id == "ICE_CLEAR_EUROPE"

    sell_leg, buy_leg = ledger.book_internal_transfer(
        transfer_id="ITR-100",
        from_book_id="eu-lng-regas",
        to_book_id="eu-pipe",
        hub="TTF",
        delivery_start=date(2027, 1, 1),
        delivery_end=date(2027, 1, 31),
        volume_mwh=Decimal("5000"),
        transfer_price=Decimal("34.50"),
        currency="EUR",
        recorded_at_utc=t0,
    )
    assert sell_leg.is_internal_transfer and buy_leg.is_internal_transfer
    assert sell_leg.parent_trade_id == "ITR-100" and buy_leg.parent_trade_id == "ITR-100"
    assert sell_leg.side == "SELL" and buy_leg.side == "BUY"


def test_imbalance_cashout_oba_and_handoff_ack() -> None:
    lines = reconcile_gas_day_imbalances(
        [
            GasDayAllocation(
                hub="NBP",
                gas_day=date(2026, 12, 8),
                shipper_code="SHP1",
                nominated_mwh=Decimal("10000"),
                allocated_mwh=Decimal("9000"),
                oba_covered=False,
                tolerance_pct=Decimal("2.0"),
                marginal_buy_price=Decimal("42.0"),
                marginal_sell_price=Decimal("32.0"),
                reference_price=Decimal("36.0"),
                currency="GBP",
            ),
            GasDayAllocation(
                hub="TTF",
                gas_day=date(2026, 12, 8),
                shipper_code="SHP1",
                nominated_mwh=Decimal("10000"),
                allocated_mwh=Decimal("9500"),
                oba_covered=True,
                reference_price=Decimal("35.0"),
                currency="EUR",
            ),
        ]
    )
    # NBP shortfall of 1,000 MWh (>2% tol) pays SMP buy (42 - 36) -> -6,000 GBP cashout loss.
    assert lines[0].billable_imbalance_mwh == Decimal("-1000")
    assert lines[0].cashout_pnl == Decimal("-6000.0")
    # TTF OBA absorbs full -500 MWh variance -> 0 billable & 0 cashout PnL.
    assert lines[1].oba_absorbed_mwh == Decimal("-500")
    assert lines[1].billable_imbalance_mwh == Decimal("0")
    assert lines[1].cashout_pnl == Decimal("0")

    ack = build_handoff_ack(
        case_id="case-123",
        etrm_trade_id="ENTRADE-998877",
        handoff_payload={"case_id": "case-123", "hub": "TTF", "mwh": 10000},
        etrm_system="Enuit ENTRADE",
    )
    assert EOD_POSITIONS_CONTRACT_VERSION == "etrm.eod_positions.v1"
    assert ack.etrm_system == "Enuit ENTRADE"
    assert len(ack.handoff_sha256) == 64
