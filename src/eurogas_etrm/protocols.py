"""Open-standard European gas protocol parsers (FIX Drop Copy, EFET CpML XML, Edig@s XML)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from xml.etree import ElementTree as ET

from eurogas_etrm.ledger import TradeVersion


def parse_fix_drop_copy(
    raw_message: str,
    *,
    delimiter: str = "\x01",
    book_id: str = "UNASSIGNED",
    hub_tag_map: dict[str, str] | None = None,
) -> TradeVersion:
    """Parse a FIX 4.4 / 5.0 SP2 ExecutionReport (35=8) or TradeCaptureReport (35=AE)."""

    sep = delimiter if delimiter in raw_message else "|"
    fields: dict[str, str] = {}
    for token in raw_message.strip().split(sep):
        if "=" in token:
            tag, val = token.split("=", 1)
            fields[tag.strip()] = val.strip()

    msg_type = fields.get("35")
    if msg_type not in {"8", "AE"}:
        raise ValueError(f"Unsupported FIX MsgType 35={msg_type!r}; expected '8' or 'AE'")

    trade_id = fields.get("1003") or fields.get("17") or fields.get("37")
    if not trade_id:
        raise ValueError("FIX drop copy missing TradeID (1003) / ExecID (17) / OrderID (37)")

    side_code = fields.get("54")
    if side_code == "1":
        side = "BUY"
    elif side_code == "2":
        side = "SELL"
    else:
        raise ValueError(f"Unsupported FIX Side 54={side_code!r}")

    symbol = fields.get("55", "")
    hub = (hub_tag_map or {}).get(symbol, symbol.split("-")[0].upper() or "TTF")
    qty = Decimal(fields.get("32") or fields.get("38") or "0")
    price = Decimal(fields.get("31") or fields.get("44") or "0")
    currency = fields.get("15", "EUR").upper()
    counterparty = fields.get("448") or fields.get("76") or "EXCHANGE_CLEARED"
    venue_mic = fields.get("30") or None

    mat_str = fields.get("541") or fields.get("200") or "20270101"
    if len(mat_str) == 6:
        start = date(int(mat_str[:4]), int(mat_str[4:6]), 1)
    else:
        start = date(int(mat_str[:4]), int(mat_str[4:6]), int(mat_str[6:8]))

    return TradeVersion(
        trade_id=trade_id,
        version=1,
        status="ACTIVE",
        book_id=fields.get("1") or book_id,
        counterparty=counterparty,
        hub=hub,
        instrument="future",
        side=side,
        delivery_start=start,
        delivery_end=start,
        volume_mwh=qty,
        fixed_price=price,
        currency=currency,
        recorded_at_utc=datetime.now(UTC),
        venue_mic=venue_mic,
        uti=fields.get("1903") or None,
    )


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_text(root: ET.Element, name: str) -> str | None:
    for elem in root.iter():
        if _strip_ns(elem.tag) == name and elem.text is not None:
            return elem.text.strip()
    return None


def parse_efet_cpml_xml(xml_text: str, *, book_id: str = "UNASSIGNED") -> TradeVersion:
    """Parse a standard EFET eCM / CpML TradeConfirmation XML document."""

    root = ET.fromstring(xml_text)
    trade_id = _find_text(root, "DocumentID") or _find_text(root, "TradeID")
    if not trade_id:
        raise ValueError("EFET CpML XML missing DocumentID / TradeID")
    hub = (_find_text(root, "DeliveryPoint") or _find_text(root, "Market") or "TTF").upper()
    buyer = _find_text(root, "BuyerParty") or "UNKNOWN_BUYER"
    seller = _find_text(root, "SellerParty") or "UNKNOWN_SELLER"
    side_raw = (_find_text(root, "Side") or "BUY").upper()
    side = "BUY" if side_raw.startswith("B") else "SELL"
    counterparty = seller if side == "BUY" else buyer
    start_s = _find_text(root, "DeliveryStartDate") or "2027-01-01"
    end_s = _find_text(root, "DeliveryEndDate") or start_s
    qty = Decimal(_find_text(root, "TotalVolume") or _find_text(root, "VolumeMWh") or "0")
    price = Decimal(_find_text(root, "Price") or "0")
    currency = (_find_text(root, "Currency") or "EUR").upper()
    uti = _find_text(root, "UniqueTransactionIdentifier") or _find_text(root, "UTI")

    return TradeVersion(
        trade_id=trade_id,
        version=1,
        status="ACTIVE",
        book_id=book_id,
        counterparty=counterparty,
        hub=hub,
        instrument="physical",
        side=side,
        delivery_start=date.fromisoformat(start_s[:10]),
        delivery_end=date.fromisoformat(end_s[:10]),
        volume_mwh=qty,
        fixed_price=price,
        currency=currency,
        recorded_at_utc=datetime.now(UTC),
        uti=uti,
    )


@dataclass(frozen=True)
class EdigasNomination:
    """Parsed Edig@s NOMINT / NOMRES / ALOCAT nomination or allocation record."""

    document_id: str
    message_type: str  # "NOMINT" | "NOMRES" | "ALOCAT"
    connection_point_eic: str
    shipper_eic: str
    gas_day: date
    quantity_kwh: Decimal
    direction: str  # "ENTRY" | "EXIT"


def parse_edigas_xml(xml_text: str) -> list[EdigasNomination]:
    """Parse an Edig@s nomination / allocation XML document."""

    root = ET.fromstring(xml_text)
    doc_id = _find_text(root, "Identification") or _find_text(root, "DocumentIdentification") or ""
    msg_type = (_find_text(root, "MessageType") or _find_text(root, "Type") or "NOMINT").upper()
    shipper = _find_text(root, "ShipperEIC") or _find_text(root, "IssuerIdentification") or ""

    items: list[EdigasNomination] = []
    for elem in root.iter():
        if _strip_ns(elem.tag) not in {"AccountTimeSeries", "TimeSeries", "NominationItem"}:
            continue
        point_eic = _find_text(elem, "ConnectionPoint") or _find_text(elem, "PointEIC") or ""
        gas_day_s = _find_text(elem, "GasDay") or _find_text(elem, "StartDate") or "2027-01-01"
        qty_s = _find_text(elem, "QuantityKWh") or _find_text(elem, "Quantity") or "0"
        direction = (_find_text(elem, "Direction") or "ENTRY").upper()
        items.append(
            EdigasNomination(
                document_id=doc_id,
                message_type=msg_type,
                connection_point_eic=point_eic,
                shipper_eic=shipper,
                gas_day=date.fromisoformat(gas_day_s[:10]),
                quantity_kwh=Decimal(qty_s),
                direction=direction,
            )
        )
    return items
