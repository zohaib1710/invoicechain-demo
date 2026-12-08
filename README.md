# InvoiceChain

A prototype for invoice financing with separate dashboards for sellers, buyers, investors and the platform.
Built with Flask, SQLite and a MultiChain blockchain over JSON-RPC.

## Setup

1. Run a MultiChain node for a chain named `invoicechain`, with a `usd` asset and the streams listed in `config.py`.
2. `pip install -r requirements.txt`
3. Set `RPC_USER`, `RPC_PASSWORD`, `RPC_PORT`, `PLATFORM_WALLET`, `PLATFORM_PASSWORD` and `FLASK_SECRET_KEY`.
4. `python app.py`

Endpoints are described in [API_REFERENCE.md](API_REFERENCE.md).

## Limits

This is a prototype, not production software. User passwords are stored in plain text, so do not use real ones.
