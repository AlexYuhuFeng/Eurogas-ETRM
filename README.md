# EurogasETRM

Decoupled ETRM ledger, open-standard European gas protocol parsers (FIX Drop Copy, EFET CpML XML, Edig@s XML), EOD trade/position reconciliation, and external ETRM bridge for **EurogasNexus Core**.

## Architecture (Pluggable `PortfolioSyncAdapter` Pattern)

```text
   [External ETRM: Endur / Allegro / other]   OR   [EurogasETRM Standalone Ledger]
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
- **External ETRM Adapter (`external_adapter.py`)**: Config-driven `PortfolioSyncAdapter` ready to bind to the firm's ETRM REST/SFTP/staging endpoints plus HMAC-SHA256 Pre-fill Handoff verification.

## Market access list (`access.py`)

Where the organisation is registered to act and who it has onboarded, as one flat table an
administrator keeps as a CSV file: one row per access, keyed by an `access_id` that is given
once and never reused.

| Column | Required | Holds |
| --- | --- | --- |
| `access_id` | yes | The stable key (letters, digits, `.`, `_`, `-`) |
| `kind` | yes | `tso`, `terminal`, `storage`, `hub`, `platform` or `counterparty` |
| `party` | yes | Who the access is with: the operator, terminal, storage site or counterparty as EurogasNexus Core names it, or the hub code |
| `status` | yes | `active`, `pending`, `suspended` or `ended` |
| `valid_from`, `valid_to` | no | First and last gas day, `YYYY-MM-DD`; blank is open |
| `party_name` | no | The name to show |
| `reference` | no | The registration's own reference, such as a shipper code |

An access can be used on a gas day when it is `active` and the day is inside its dates. An
access that is over is marked `ended`; its row stays, so the key is kept. The list holds no
password, token, certificate or account number, and a file with such a column is refused.

```bash
python -m eurogas_etrm.access_cli check market_access.csv --previous last_version.csv
python -m eurogas_etrm.access_cli export market_access.csv --out market_access.export.csv
python -m eurogas_etrm.access_cli export market_access.csv --format json
python -m eurogas_etrm.access_cli show market_access.csv --on 2026-12-10
```

`check` names every problem with its line. `--previous` also checks the keys against the
version before: no key is gone and none has changed its kind or party. `export` writes the
checked rows in a fixed order as `etrm.market_access.v1`, the file EurogasNexus Core imports
as its read copy, or as JSON for any other system. `examples/market_access.example.csv`
shows the shape with invented rows; keep the real list outside this repository.

## Shared file contracts

`contracts/` holds a pinned copy of the machine-readable contracts and invented samples for
`etrm.market_access.v1` (written here) and `etrm.bookings.v1` (read by EurogasNexus Core),
copied from Eurogas-Nexus `contracts/`. `tests/test_shared_contracts.py` fails when a copy
changes without its SHA-256 pin, or when the export no longer matches the contract: update
the files and the pins together with Nexus.

## Quick Start

```bash
pip install -e ".[dev]"
pytest -q
```
