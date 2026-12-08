# EurogasETRM

Decoupled ETRM ledger, open-standard European gas protocol parsers (FIX Drop Copy, EFET CpML XML, Edig@s XML), EOD trade/position reconciliation, and **external ETRM ()** / external ETRM bridge for **EurogasNexus Core**.

## Architecture (Pluggable `PortfolioSyncAdapter` Pattern)

```text
   [external ETRM / Endur / Allegro]   OR   [EurogasETRM Standalone Ledger]
                 │                                       │
                 └────────── PortfolioSyncAdapter ───────┘
                                     │
         • Inbound: Versioned trades (fixed/indexed/options), EOD positions, nominations
         • Outbound: Stateless HMAC-signed Pre-fill Handoff tickets + Ack callback
                                     ▼
                         EurogasNexus Core (Route A)
```

## Features
- **Immutable Versioned Trade Ledger (`ledger.py`)**: Full lifecycle (`book`, `amend`, `soft-cancel`, `novation`, `allocation`, internal inter-book transfers), floating/index pricing formulas, option terms, ACER REMIT `UTI`/`LEI`/`MIC`, and point-in-time `as_of(instant)` replay.
- **Open-Standard Parsers (`protocols.py`)**: FIX 4.4/5.0 Drop Copy (`35=8`, `35=AE`), EFET CpML confirmation XML, and Edig@s (`NOMINT`/`NOMRES`/`ALOCAT`) XML.
- **EOD Position Reconciliation (`reconciliation.py`)**: Exact `Decimal` comparison of Core vs. ETRM positions by `(book_id, hub, delivery_month)`.
- **external ETRM Adapter (`external_adapter.py`)**: Config-driven `PortfolioSyncAdapter` ready to bind to external ETRM REST/SFTP/staging endpoints plus HMAC-SHA256 Pre-fill Handoff verification.

## Quick Start

```bash
pip install -e ".[dev]"
pytest -q
```
