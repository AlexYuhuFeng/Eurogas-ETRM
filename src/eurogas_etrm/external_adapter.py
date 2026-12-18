"""Pluggable ETRM adapters implementing Core's PortfolioSyncAdapter contract."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from eurogas_etrm.ledger import TradeLedger, TradeVersion


@dataclass(frozen=True)
class PrefillReceipt:
    system_name: str
    idempotency_key: str
    status: str  # "accepted" | "booked" | "rejected"
    external_trade_id: str | None = None
    detail: str = ""


def verify_handoff_signature(
    payload: Mapping[str, Any],
    *,
    signature_hex: str,
    shared_secret: str,
) -> bool:
    """Verify HMAC-SHA256 signature on a stateless Pre-fill hand-off pack from Core."""

    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    expected = hmac.new(shared_secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex.removeprefix("sha256:"))


class LocalLedgerSyncAdapter:
    """In-house ETRM adapter backed by :class:`TradeLedger` (for desks without external ETRM)."""

    system_name = "EurogasETRM"

    def __init__(self, ledger: TradeLedger, *, handoff_secret: str | None = None) -> None:
        self.ledger = ledger
        self.handoff_secret = handoff_secret
        self._receipts: dict[str, PrefillReceipt] = {}

    def pull_trades(
        self, *, since_cursor: str | None = None
    ) -> tuple[Sequence[Mapping[str, Any]], str | None]:
        now = datetime.now(UTC)
        rows = [
            {
                "trade_id": t.trade_id,
                "version": t.version,
                "status": t.status,
                "book_id": t.book_id,
                "counterparty": t.counterparty,
                "hub": t.hub,
                "instrument": t.instrument,
                "side": t.side,
                "delivery_start": t.delivery_start.isoformat(),
                "delivery_end": t.delivery_end.isoformat(),
                "volume_mwh": str(t.volume_mwh),
                "fixed_price": str(t.fixed_price) if t.fixed_price is not None else None,
                "currency": t.currency,
                "uti": t.uti,
            }
            for t in self.ledger.as_of(now)
        ]
        return rows, now.isoformat()

    def pull_positions(self, *, as_of_utc: datetime) -> Sequence[Mapping[str, Any]]:
        totals: dict[tuple[str, str, str], Decimal] = {}
        for t in self.ledger.as_of(as_of_utc):
            month = t.delivery_start.strftime("%Y-%m")
            key = (t.book_id, t.hub.upper(), month)
            signed = t.volume_mwh if t.side == "BUY" else -t.volume_mwh
            totals[key] = totals.get(key, Decimal("0")) + signed
        return [
            {
                "book_id": book_id,
                "hub": hub,
                "delivery_month": month,
                "net_mwh": str(mwh),
            }
            for (book_id, hub, month), mwh in sorted(totals.items())
        ]

    def submit_prefill_handoff(self, handoff_pack: Mapping[str, Any]) -> PrefillReceipt:
        idem = str(handoff_pack.get("idempotency_key") or "").strip()
        if not idem:
            return PrefillReceipt(
                system_name=self.system_name,
                idempotency_key="",
                status="rejected",
                detail="missing idempotency_key",
            )
        if idem in self._receipts:
            return self._receipts[idem]
        if self.handoff_secret:
            sig = str(handoff_pack.get("signature") or "")
            body = handoff_pack.get("payload") or {}
            if not verify_handoff_signature(
                body, signature_hex=sig, shared_secret=self.handoff_secret
            ):
                return PrefillReceipt(
                    system_name=self.system_name,
                    idempotency_key=idem,
                    status="rejected",
                    detail="invalid HMAC signature",
                )
        payload = handoff_pack.get("payload") or handoff_pack
        ext_id = f"etrm-{idem[:12]}"
        trade = TradeVersion(
            trade_id=ext_id,
            version=1,
            status="ACTIVE",
            book_id=str(payload.get("book_id") or "UNASSIGNED"),
            counterparty=str(payload.get("counterparty") or "PENDING"),
            hub=str(payload.get("hub") or "TTF").upper(),
            instrument=str(payload.get("instrument") or "forward"),
            side=str(payload.get("side") or "BUY").upper(),
            delivery_start=datetime.fromisoformat(
                str(payload.get("delivery_start") or "2027-01-01")
            ).date(),
            delivery_end=datetime.fromisoformat(
                str(payload.get("delivery_end") or "2027-01-31")
            ).date(),
            volume_mwh=Decimal(str(payload.get("volume_mwh") or "0")),
            fixed_price=Decimal(str(payload.get("fixed_price") or "0")),
            currency=str(payload.get("currency") or "EUR").upper(),
            recorded_at_utc=datetime.now(UTC),
        )
        self.ledger.book(trade)
        receipt = PrefillReceipt(
            system_name=self.system_name,
            idempotency_key=idem,
            status="booked",
            external_trade_id=ext_id,
        )
        self._receipts[idem] = receipt
        return receipt


@dataclass(frozen=True)
class ExternalEtrmConfig:
    """Deployment-supplied configuration for the firm's external ETRM (no proprietary names or URLs
    hard-coded)."""

    base_url: str
    api_token: str
    trades_path: str = "/api/v1/trades"
    positions_path: str = "/api/v1/positions"
    prefill_path: str = "/api/v1/deals/prefill"
    timeout_seconds: float = 20.0
    #: The name receipts and reconciliations show; the deployment sets the firm's own.
    system_name: str = "external ETRM"


class ExternalEtrmSyncAdapter:
    """Configurable PortfolioSyncAdapter for the firm's ETRM, bound by deployment config."""

    def __init__(
        self,
        config: ExternalEtrmConfig,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config = config
        self.system_name = config.system_name
        self._client = httpx.Client(
            base_url=config.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {config.api_token}"},
            timeout=config.timeout_seconds,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def pull_trades(
        self, *, since_cursor: str | None = None
    ) -> tuple[Sequence[Mapping[str, Any]], str | None]:
        params = {"cursor": since_cursor} if since_cursor else None
        resp = self._client.get(self.config.trades_path, params=params)
        resp.raise_for_status()
        body = resp.json()
        return list(body.get("items") or body.get("data") or []), body.get("next_cursor")

    def pull_positions(self, *, as_of_utc: datetime) -> Sequence[Mapping[str, Any]]:
        resp = self._client.get(
            self.config.positions_path,
            params={"as_of": as_of_utc.astimezone(UTC).isoformat()},
        )
        resp.raise_for_status()
        body = resp.json()
        return list(body.get("items") or body.get("data") or [])

    def submit_prefill_handoff(self, handoff_pack: Mapping[str, Any]) -> PrefillReceipt:
        idem = str(handoff_pack.get("idempotency_key") or "")
        resp = self._client.post(
            self.config.prefill_path,
            json=dict(handoff_pack),
            headers={"Idempotency-Key": idem},
        )
        resp.raise_for_status()
        body = resp.json()
        return PrefillReceipt(
            system_name=self.system_name,
            idempotency_key=idem,
            status=str(body.get("status") or "accepted"),
            external_trade_id=body.get("trade_id") or body.get("external_trade_id"),
            detail=str(body.get("detail") or ""),
        )
