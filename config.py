# RPC credentials & constants (set these as environment variables)
import os

RPC_HOST = "127.0.0.1"
CHAIN = "invoicechain"

# CRITICAL: Define single asset
ASSET_MAIN = "usd"
ASSET_NAME = "usd"  # Keep for backward compatibility

# Platform wallet address (genesis node)
PLATFORM_WALLET = os.environ.get("PLATFORM_WALLET", "")
PLATFORM_ADDRESS = PLATFORM_WALLET  # Keep for backward compatibility

RPC_CREDENTIALS = {
    "genesis": {
        "rpcuser": os.environ.get("RPC_USER", ""),
        "rpcpassword": os.environ.get("RPC_PASSWORD", ""),
        "rpcport": int(os.environ.get("RPC_PORT", "5764")),
    },
}

# All 10 stream names (existing streams on blockchain)
STREAM_ROOT = "root"
STREAM_INVOICES = "invoices"
STREAM_BIDS = "bids"
STREAM_PAYMENTS = "payments"
STREAM_INVESTMENTS = "investments"
STREAM_RETAIL = "retail"
STREAM_ACTIVITY = "activity"
STREAM_INVITATIONS = "invitations"
STREAM_REPAYMENTS = "repayments"
STREAM_DEPOSITS = "deposits"
STREAM_FEES = "fees"

# All streams list for iteration
ALL_STREAMS = [
    STREAM_ROOT, STREAM_INVOICES, STREAM_BIDS, STREAM_PAYMENTS,
    STREAM_INVESTMENTS, STREAM_RETAIL, STREAM_ACTIVITY, STREAM_INVITATIONS,
    STREAM_REPAYMENTS, STREAM_DEPOSITS, STREAM_FEES
]

# Backward compatibility
STREAMS = {
    "ROOT": STREAM_ROOT,
    "INVOICES": STREAM_INVOICES,
    "BIDS": STREAM_BIDS,
    "PAYMENTS": STREAM_PAYMENTS,
    "INVESTMENTS": STREAM_INVESTMENTS,
    "RETAIL": STREAM_RETAIL,
    "ACTIVITY": STREAM_ACTIVITY,
    "INVITATIONS": STREAM_INVITATIONS,
    "REPAYMENTS": STREAM_REPAYMENTS,
    "DEPOSITS": STREAM_DEPOSITS,
    "FEES": STREAM_FEES
}