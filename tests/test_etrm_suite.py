"""Comprehensive tests for EurogasETRM ledger, FIX/EFET/Edig@s parsers, recon & external ETRM."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx

from eurogas_etrm import (
    ExternalEtrmConfig,
    ExternalEtrmSyncAdapter,
    LocalLedgerSyncAdapter,
    OptionTerms,
    PositionRow,
    PricingFormula,
    TradeLedger,
    TradeVersion,
    parse_edigas_xml,
    parse_efet_cpml_xml,
    parse_fix_drop_copy,
    reconcile_positions,
)


def test_trade_ledger_lifecycle_and_as_of_replay() -> None:
    ledger = TradeLedger()
    t1 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)

    base = TradeVersion(
        trade_id="TR-100",
        version=1,
        status="ACTIVE",
        book_id="BOOK-TTF",
        counterparty="Shell Energy",
        hub="TTF",
        instrument="physical",
        side="BUY",
        delivery_start=date(2027, 1, 1),
        delivery_end=date(2027, 1, 31),
        volume_mwh=Decimal("10000"),
        currency="EUR",
        recorded_at_utc=t1,
        pricing_formula=PricingFormula(
            index_hub="TTF", index_product="M+1", spread=Decimal("0.35")
        ),
        option_terms=OptionTerms(
            call_put="CALL", strike=Decimal("40"), expiry_date=date(2026, 12, 28)
        ),
        uti="UTI-EU-2026-100",
    )
    ledger.book(base)
    ledger.amend("TR-100", recorded_at_utc=t2, volume_mwh=Decimal("12000"))
    ledger.cancel("TR-100", cancelled_at_utc=t3)

    # Point-in-time replay recovers exact historical volume before cancellation.
    snap1 = ledger.as_of(t1)
    assert len(snap1) == 1 and snap1[0].volume_mwh == Decimal("10000")
    snap2 = ledger.as_of(t2)
    assert len(snap2) == 1 and snap2[0].volume_mwh == Decimal("12000")
    assert ledger.as_of(t3) == []
    assert ledger.as_of(t3, include_cancelled=True)[0].status == "CANCELLED"

    # Novation & allocation
    ledger.book(
        TradeVersion(
            trade_id="TR-200",
            version=1,
            status="ACTIVE",
            book_id="BOOK-EU",
            counterparty="Equinor",
            hub="TTF",
            instrument="forward",
            side="SELL",
            delivery_start=date(2027, 2, 1),
            delivery_end=date(2027, 2, 28),
            volume_mwh=Decimal("5000"),
            fixed_price=Decimal("38.50"),
            currency="EUR",
            recorded_at_utc=t1,
        )
    )
    novated = ledger.novate(
        "TR-200",
        new_trade_id="TR-200-NOV",
        new_counterparty="ICE Clear Europe",
        effective_at_utc=t2,
    )
    assert novated.novated_from_trade_id == "TR-200"
    children = ledger.allocate(
        "TR-200-NOV",
        allocations=[
            ("TR-200-A", "BOOK-NL", Decimal("3000")),
            ("TR-200-B", "BOOK-UK", Decimal("2000")),
        ],
        recorded_at_utc=t3,
    )
    assert len(children) == 2


def test_open_standard_fix_efet_and_edigas_parsers() -> None:
    fix = (
        "8=FIX.4.4|35=8|17=EXEC-99|54=1|55=TTF-JAN27|32=7440|31=39.25|15=EUR|541=20270101|30=NDEX|"
    )
    t_fix = parse_fix_drop_copy(fix, book_id="BOOK-TTF")
    assert t_fix.trade_id == "EXEC-99"
    assert t_fix.hub == "TTF" and t_fix.side == "BUY" and t_fix.fixed_price == Decimal("39.25")

    efet_xml = """
    <TradeConfirmation>
      <DocumentID>EFET-2026-42</DocumentID>
      <DeliveryPoint>ZTP</DeliveryPoint>
      <BuyerParty>DeskGas BV</BuyerParty>
      <SellerParty>Fluxys Counterparty</SellerParty>
      <Side>BUY</Side>
      <DeliveryStartDate>2027-01-01</DeliveryStartDate>
      <DeliveryEndDate>2027-01-31</DeliveryEndDate>
      <TotalVolume>15000</TotalVolume>
      <Price>41.10</Price>
      <Currency>EUR</Currency>
      <UTI>UTI-EFET-42</UTI>
    </TradeConfirmation>
    """
    t_efet = parse_efet_cpml_xml(efet_xml, book_id="BOOK-BE")
    assert t_efet.trade_id == "EFET-2026-42" and t_efet.hub == "ZTP" and t_efet.uti == "UTI-EFET-42"

    edigas_xml = """
    <NominationDocument>
      <Identification>NOM-2026-12-08</Identification>
      <MessageType>NOMINT</MessageType>
      <ShipperEIC>21X000000001234A</ShipperEIC>
      <AccountTimeSeries>
        <ConnectionPoint>21Z000000000056K</ConnectionPoint>
        <GasDay>2026-12-09</GasDay>
        <QuantityKWh>24000000</QuantityKWh>
        <Direction>EXIT</Direction>
      </AccountTimeSeries>
    </NominationDocument>
    """
    noms = parse_edigas_xml(edigas_xml)
    assert len(noms) == 1
    assert noms[0].message_type == "NOMINT"
    assert noms[0].quantity_kwh == Decimal("24000000")


def test_position_reconciliation_and_hmac_prefill_and_external_adapter() -> None:
    breaks = reconcile_positions(
        [PositionRow("BOOK-TTF", "TTF", "2027-01", Decimal("10000"), Decimal("50000"))],
        [PositionRow("BOOK-TTF", "TTF", "2027-01", Decimal("9500"), Decimal("48000"))],
    )
    assert len(breaks) == 1 and breaks[0].reason == "volume_and_mtm_mismatch"

    secret = "handoff-shared-secret"
    payload = {
        "book_id": "BOOK-TTF",
        "counterparty": "ICE",
        "hub": "TTF",
        "side": "BUY",
        "delivery_start": "2027-01-01",
        "delivery_end": "2027-01-31",
        "volume_mwh": "7440",
        "fixed_price": "38.00",
        "currency": "EUR",
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()

    local = LocalLedgerSyncAdapter(TradeLedger(), handoff_secret=secret)
    receipt = local.submit_prefill_handoff(
        {"idempotency_key": "idem-001", "signature": f"sha256:{sig}", "payload": payload}
    )
    assert receipt.status == "booked" and receipt.external_trade_id == "etrm-idem-001"
    # Idempotent replay returns identical receipt without double-booking
    replay = local.submit_prefill_handoff(
        {"idempotency_key": "idem-001", "signature": f"sha256:{sig}", "payload": payload}
    )
    assert replay == receipt
    trades, _ = local.pull_trades()
    assert len(trades) == 1

    # External ETRM configurable adapter roundtrip
    def external_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/deals/prefill":
            return httpx.Response(200, json={"status": "accepted", "trade_id": "ENT-8881"})
        if request.url.path == "/api/v1/positions":
            return httpx.Response(
                200, json={"items": [{"book_id": "B1", "hub": "TTF", "net_mwh": "500"}]}
            )
        return httpx.Response(200, json={"items": [], "next_cursor": "c2"})

    external = ExternalEtrmSyncAdapter(
        ExternalEtrmConfig(base_url="https://etrm.example.invalid", api_token="etrm-test-token"),
        transport=httpx.MockTransport(external_handler),
    )
    try:
        r_ent = external.submit_prefill_handoff(
            {"idempotency_key": "idem-ent-1", "payload": payload}
        )
        assert r_ent.status == "accepted" and r_ent.external_trade_id == "ENT-8881"
        assert r_ent.system_name == "external ETRM"
        pos = external.pull_positions(as_of_utc=datetime(2026, 12, 8, tzinfo=UTC))
        assert len(pos) == 1
    finally:
        external.close()
