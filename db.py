import sqlite3
import time

DB_FILE = "invoices.db"

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # Users table - name is NOT unique (users can have same name but different wallet)
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        role TEXT,
        password TEXT,
        wallet TEXT UNIQUE
    )
    """)
    
    # Check if invoices table exists with old schema and migrate
    c.execute("PRAGMA table_info(invoices)")
    invoice_columns = [column[1] for column in c.fetchall()]
    
    if 'seller_role' in invoice_columns and 'seller_wallet' not in invoice_columns:
        # Old schema exists, need to migrate
        print("Migrating invoices table schema...")
        c.execute("ALTER TABLE invoices RENAME TO invoices_old")
        c.execute("""
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT UNIQUE,
            seller_wallet TEXT,
            buyer_wallet TEXT,
            amount REAL,
            details TEXT,
            period INTEGER,
            payment_date TEXT,
            status TEXT,
            created_ts INTEGER,
            txid TEXT,
            deposit_amount REAL DEFAULT 0.0,
            financing_type INTEGER,
            discount_rate REAL,
            bidding_period_end INTEGER,
            winning_investor_wallet TEXT,
            funded_amount REAL DEFAULT 0.0
        )
        """)
        # Copy data from old table (use seller_role as seller_wallet for now)
        c.execute("""
        INSERT INTO invoices (invoice_id, seller_wallet, buyer_wallet, amount, details, period, payment_date, status, created_ts, txid)
        SELECT invoice_id, seller_role, buyer_role, amount, details, 
               COALESCE(period_days, 30), payment_date, status, created_ts, NULL
        FROM invoices_old
        """)
        c.execute("DROP TABLE invoices_old")
        print("Invoices table migration completed.")
    else:
        # Create new invoices table if it doesn't exist
        c.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id TEXT UNIQUE NOT NULL,
            seller_wallet TEXT,
            buyer_wallet TEXT,
            amount REAL,
            details TEXT,
            period INTEGER,
            payment_date TEXT,
            status TEXT,
            created_ts INTEGER,
            txid TEXT NOT NULL,
            deposit_amount REAL DEFAULT 0.0,
            financing_type INTEGER,
            discount_rate REAL,
            bidding_period_end INTEGER,
            winning_investor_wallet TEXT,
            funded_amount REAL DEFAULT 0.0
        )
        """)
        
        # Add missing financing columns if they don't exist
        # (an empty column list means the table was just created with every column)
        if invoice_columns and 'financing_type' not in invoice_columns:
            print("Adding financing columns to invoices table...")
            if 'deposit_amount' not in invoice_columns:
                c.execute("ALTER TABLE invoices ADD COLUMN deposit_amount REAL DEFAULT 0.0")
            if 'financing_type' not in invoice_columns:
                c.execute("ALTER TABLE invoices ADD COLUMN financing_type INTEGER")
            if 'discount_rate' not in invoice_columns:
                c.execute("ALTER TABLE invoices ADD COLUMN discount_rate REAL")
            if 'bidding_period_end' not in invoice_columns:
                c.execute("ALTER TABLE invoices ADD COLUMN bidding_period_end INTEGER")
            if 'winning_investor_wallet' not in invoice_columns:
                c.execute("ALTER TABLE invoices ADD COLUMN winning_investor_wallet TEXT")
            if 'funded_amount' not in invoice_columns:
                c.execute("ALTER TABLE invoices ADD COLUMN funded_amount REAL DEFAULT 0.0")
            print("Financing columns added successfully.")
    
    # Check if activities table exists with old schema and migrate
    c.execute("PRAGMA table_info(activities)")
    columns = [column[1] for column in c.fetchall()]
    
    if 'actor_role' in columns and 'actor_wallet' not in columns:
        # Old schema exists, need to migrate
        print("Migrating activities table schema...")
        c.execute("ALTER TABLE activities RENAME TO activities_old")
        c.execute("""
        CREATE TABLE activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wallet TEXT,
            role TEXT,
            action TEXT,
            txid TEXT,
            timestamp INTEGER
        )
        """)
        # Copy data from old table (use actor_role as actor_wallet for now)
        c.execute("""
        INSERT INTO activity_logs (wallet, role, action, txid, timestamp)
        SELECT actor_role, 'unknown', text, NULL, ts FROM activities_old
        """)
        c.execute("DROP TABLE activities_old")
        c.execute("DROP TABLE IF EXISTS activities")
        print("Activities table migration completed.")
    else:
        # Drop old activities table and create new activity_logs table
        c.execute("DROP TABLE IF EXISTS activities")
        c.execute("""
        CREATE TABLE IF NOT EXISTS activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wallet TEXT,
            role TEXT,
            action TEXT,
            txid TEXT,
            timestamp INTEGER
        )
        """)
    
    # Deposit requests table with migration
    c.execute("PRAGMA table_info(deposit_requests)")
    deposit_request_columns = [column[1] for column in c.fetchall()]
    
    if deposit_request_columns:
        # Table exists, check if it has the deposit_id column
        if 'deposit_id' not in deposit_request_columns:
            print("Migrating deposit_requests table to add deposit_id column...")
            c.execute("ALTER TABLE deposit_requests RENAME TO deposit_requests_old")
            c.execute("""
            CREATE TABLE deposit_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                deposit_id TEXT UNIQUE NOT NULL,
                wallet TEXT,
                amount REAL,
                purpose TEXT,
                status TEXT,
                ts INTEGER,
                txid TEXT
            )
            """)
            # Migrate data - generate deposit_id for existing records
            c.execute("""
            INSERT INTO deposit_requests (id, deposit_id, wallet, amount, purpose, status, ts, txid)
            SELECT id, 'DEP_' || ts || '_' || substr(wallet, -8), wallet, amount, purpose, status, ts, txid
            FROM deposit_requests_old
            """)
            c.execute("DROP TABLE deposit_requests_old")
            print("Deposit requests table migration completed.")
    else:
        # Create new table if it doesn't exist
        c.execute("""
        CREATE TABLE IF NOT EXISTS deposit_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deposit_id TEXT UNIQUE NOT NULL,
            wallet TEXT,
            amount REAL,
            purpose TEXT,
            status TEXT,
            ts INTEGER,
            txid TEXT
        )
        """)
    
    # Investments table
    c.execute("""
    CREATE TABLE IF NOT EXISTS investments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        investor_wallet TEXT,
        invoice_id TEXT,
        amount REAL,
        status TEXT,
        timestamp INTEGER,
        txid TEXT
    )
    """)
    
    # Bids table for Models 2 & 3 (Bidding)
    c.execute("""
    CREATE TABLE IF NOT EXISTS bids (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_id TEXT,
        investor_wallet TEXT,
        discount_rate REAL,
        bid_time INTEGER,
        txid TEXT
    )
    """)
    
    # Retail fractional investments for Model 4
    c.execute("""
    CREATE TABLE IF NOT EXISTS retail_investments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_id TEXT,
        investor_wallet TEXT,
        fractional_amount REAL,
        discount_rate REAL,
        investment_time INTEGER,
        txid TEXT
    )
    """)
    
    conn.commit()
    conn.close()

def add_user(name, role, password, wallet):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO users(name,role,password,wallet) VALUES (?,?,?,?)",
              (name, role, password, wallet))
    conn.commit()
    conn.close()

def get_user_by_wallet(wallet):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT name, role, password, wallet FROM users WHERE wallet=?", (wallet,))
    r = c.fetchone()
    conn.close()
    if r:
        return {"name": r[0], "role": r[1], "password": r[2], "wallet": r[3]}
    return None

def get_user_address(name):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT wallet FROM users WHERE name=?", (name,))
    r = c.fetchone()
    conn.close()
    if r:
        return r[0]
    return None

def get_user_by_name(name):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT name, role, password, wallet FROM users WHERE name=?", (name,))
    r = c.fetchone()
    conn.close()
    if r:
        return {"name": r[0], "role": r[1], "password": r[2], "wallet": r[3]}
    return None

def add_invoice(invoice_id, seller_wallet, buyer_wallet, amount, details, period, payment_date, status="created", txid=None, deposit_amount=0.0):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("""INSERT INTO invoices(invoice_id, seller_wallet, buyer_wallet, amount, details, 
                 period, payment_date, status, created_ts, txid, deposit_amount) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
              (invoice_id, seller_wallet, buyer_wallet, amount, details, period, payment_date, status, int(time.time()), txid, deposit_amount))
    conn.commit()
    conn.close()

def get_invoices_by_wallet(wallet):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM invoices WHERE seller_wallet=? OR buyer_wallet=?", (wallet, wallet))
    rows = c.fetchall()
    conn.close()
    invoices = []
    for row in rows:
        invoices.append({
            "id": row[0], "invoice_id": row[1], "seller_wallet": row[2], "buyer_wallet": row[3],
            "amount": row[4], "details": row[5], "period": row[6], "payment_date": row[7],
            "status": row[8], "created_ts": row[9], "txid": row[10] if len(row) > 10 else None,
            "deposit_amount": row[11] if len(row) > 11 else 0.0,
            "financing_type": row[12] if len(row) > 12 else None,
            "discount_rate": row[13] if len(row) > 13 else None,
            "bidding_period_end": row[14] if len(row) > 14 else None,
            "winning_investor_wallet": row[15] if len(row) > 15 else None,
            "funded_amount": row[16] if len(row) > 16 else 0.0
        })
    return invoices

def get_all_invoices():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM invoices")
    rows = c.fetchall()
    conn.close()
    invoices = []
    for row in rows:
        invoices.append({
            "id": row[0], "invoice_id": row[1], "seller_wallet": row[2], "buyer_wallet": row[3],
            "amount": row[4], "details": row[5], "period": row[6], "payment_date": row[7],
            "status": row[8], "created_ts": row[9], "txid": row[10] if len(row) > 10 else None,
            "deposit_amount": row[11] if len(row) > 11 else 0.0,
            "financing_type": row[12] if len(row) > 12 else None,
            "discount_rate": row[13] if len(row) > 13 else None,
            "bidding_period_end": row[14] if len(row) > 14 else None,
            "winning_investor_wallet": row[15] if len(row) > 15 else None,
            "funded_amount": row[16] if len(row) > 16 else 0.0
        })
    return invoices

def get_invoice_by_id(invoice_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM invoices WHERE invoice_id=?", (invoice_id,))
    row = c.fetchone()
    conn.close()
    if row:
        return {
            "id": row[0], "invoice_id": row[1], "seller_wallet": row[2], "buyer_wallet": row[3],
            "amount": row[4], "details": row[5], "period": row[6], "payment_date": row[7],
            "status": row[8], "created_ts": row[9], "txid": row[10] if len(row) > 10 else None,
            "deposit_amount": row[11] if len(row) > 11 else 0.0,
            "financing_type": row[12] if len(row) > 12 else None,
            "discount_rate": row[13] if len(row) > 13 else None,
            "bidding_period_end": row[14] if len(row) > 14 else None,
            "winning_investor_wallet": row[15] if len(row) > 15 else None,
            "funded_amount": row[16] if len(row) > 16 else 0.0
        }
    return None

def update_invoice_status(invoice_id, status):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("UPDATE invoices SET status=? WHERE invoice_id=?", (status, invoice_id))
    conn.commit()
    conn.close()

# Activity logging with blockchain txid
def log_activity(wallet, role, action, txid=None):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO activity_logs(wallet, role, action, txid, timestamp) VALUES (?,?,?,?,?)",
              (wallet, role, action, txid, int(time.time())))
    conn.commit()
    conn.close()

def get_all_activities():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM activity_logs ORDER BY timestamp DESC LIMIT 50")
    rows = c.fetchall()
    conn.close()
    activities = []
    for row in rows:
        activities.append({
            "id": row[0], "wallet": row[1], "role": row[2], "action": row[3],
            "txid": row[4], "timestamp": row[5]
        })
    return activities

# Deposit requests with blockchain txid
def add_deposit_request(wallet, amount, purpose, status="pending", txid=None, deposit_id=None):
    if not deposit_id:
        deposit_id = f"DEP_{int(time.time())}_{wallet[-8:]}"
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO deposit_requests(deposit_id, wallet, amount, purpose, status, ts, txid) VALUES (?,?,?,?,?,?,?)",
              (deposit_id, wallet, amount, purpose, status, int(time.time()), txid))
    conn.commit()
    conn.close()
    return deposit_id

def get_deposits_by_wallet(wallet):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM deposit_requests WHERE wallet=?", (wallet,))
    rows = c.fetchall()
    conn.close()
    deposits = []
    for row in rows:
        deposits.append({
            "id": row[0], "deposit_id": row[1], "wallet": row[2], "amount": row[3], 
            "purpose": row[4], "status": row[5], "ts": row[6], "txid": row[7] if len(row) > 7 else None
        })
    return deposits

def get_all_deposits():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM deposit_requests ORDER BY ts DESC")
    rows = c.fetchall()
    conn.close()
    deposits = []
    for row in rows:
        deposits.append({
            "id": row[0], "deposit_id": row[1], "wallet": row[2], "amount": row[3], 
            "purpose": row[4], "status": row[5], "ts": row[6], "txid": row[7] if len(row) > 7 else None
        })
    return deposits

# Investment functions
def add_investment(investor_wallet, invoice_id, amount, status="active", txid=None):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO investments(investor_wallet, invoice_id, amount, status, timestamp, txid) VALUES (?,?,?,?,?,?)",
              (investor_wallet, invoice_id, amount, status, int(time.time()), txid))
    conn.commit()
    conn.close()

def get_investments_by_wallet(wallet):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM investments WHERE investor_wallet=?", (wallet,))
    rows = c.fetchall()
    conn.close()
    investments = []
    for row in rows:
        investments.append({
            "id": row[0], "investor_wallet": row[1], "invoice_id": row[2], "amount": row[3],
            "status": row[4], "timestamp": row[5], "txid": row[6] if len(row) > 6 else None
        })
    return investments

def update_invoice_txid(invoice_id, txid):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("UPDATE invoices SET txid=? WHERE invoice_id=?", (txid, invoice_id))
    conn.commit()
    conn.close()

def update_deposit_status(deposit_id, status, txid=None):
    """Update deposit request status to prevent multiple approvals/rejections"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    if txid:
        c.execute("UPDATE deposit_requests SET status=?, txid=? WHERE id=?", (status, txid, deposit_id))
    else:
        c.execute("UPDATE deposit_requests SET status=? WHERE id=?", (status, deposit_id))
    conn.commit()
    conn.close()

# Legacy function for compatibility
def log_action(wallet, action):
    log_activity(wallet, "unknown", action)

# ========== Financing Platform Functions ==========

def update_invoice_financing(invoice_id, financing_type=None, discount_rate=None, bidding_period_end=None, 
                             winning_investor_wallet=None, funded_amount=None, status=None):
    """Update invoice with financing details"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    updates = []
    params = []
    
    if financing_type is not None:
        updates.append("financing_type=?")
        params.append(financing_type)
    if discount_rate is not None:
        updates.append("discount_rate=?")
        params.append(discount_rate)
    if bidding_period_end is not None:
        updates.append("bidding_period_end=?")
        params.append(bidding_period_end)
    if winning_investor_wallet is not None:
        updates.append("winning_investor_wallet=?")
        params.append(winning_investor_wallet)
    if funded_amount is not None:
        updates.append("funded_amount=?")
        params.append(funded_amount)
    if status is not None:
        updates.append("status=?")
        params.append(status)
    
    if updates:
        params.append(invoice_id)
        query = f"UPDATE invoices SET {', '.join(updates)} WHERE invoice_id=?"
        c.execute(query, params)
        conn.commit()
    
    conn.close()

def add_bid(invoice_id, investor_wallet, discount_rate, bid_time, txid=None):
    """Record a bid for Models 2 & 3"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO bids(invoice_id, investor_wallet, discount_rate, bid_time, txid) VALUES (?,?,?,?,?)",
              (invoice_id, investor_wallet, discount_rate, bid_time, txid))
    conn.commit()
    conn.close()

def get_bids_for_invoice(invoice_id):
    """Get all bids for an invoice"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM bids WHERE invoice_id=? ORDER BY discount_rate DESC", (invoice_id,))
    rows = c.fetchall()
    conn.close()
    bids = []
    for row in rows:
        bids.append({
            "id": row[0], "invoice_id": row[1], "investor_wallet": row[2], "discount_rate": row[3],
            "bid_time": row[4], "txid": row[5]
        })
    return bids

def add_retail_investment(invoice_id, investor_wallet, fractional_amount, discount_rate, investment_time, txid=None):
    """Record a fractional investment for Model 4"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO retail_investments(invoice_id, investor_wallet, fractional_amount, discount_rate, investment_time, txid) VALUES (?,?,?,?,?,?)",
              (invoice_id, investor_wallet, fractional_amount, discount_rate, investment_time, txid))
    conn.commit()
    conn.close()

def get_retail_investments_for_invoice(invoice_id):
    """Get all fractional investments for an invoice"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM retail_investments WHERE invoice_id=?", (invoice_id,))
    rows = c.fetchall()
    conn.close()
    investments = []
    for row in rows:
        investments.append({
            "id": row[0], "invoice_id": row[1], "investor_wallet": row[2], "fractional_amount": row[3],
            "discount_rate": row[4], "investment_time": row[5], "txid": row[6]
        })
    return investments

def get_invoices_by_status(status):
    """Get all invoices with a specific status"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM invoices WHERE status=?", (status,))
    rows = c.fetchall()
    conn.close()
    invoices = []
    for row in rows:
        invoices.append({
            "id": row[0], "invoice_id": row[1], "seller_wallet": row[2], "buyer_wallet": row[3],
            "amount": row[4], "details": row[5], "period": row[6], "payment_date": row[7],
            "status": row[8], "created_ts": row[9], "txid": row[10] if len(row) > 10 else None,
            "deposit_amount": row[11] if len(row) > 11 else 0.0,
            "financing_type": row[12] if len(row) > 12 else None,
            "discount_rate": row[13] if len(row) > 13 else None,
            "bidding_period_end": row[14] if len(row) > 14 else None,
            "winning_investor_wallet": row[15] if len(row) > 15 else None,
            "funded_amount": row[16] if len(row) > 16 else 0.0
        })
    return invoices

def update_investment(invoice_id, investor_wallet, status, amount=None):
    """Update investment status"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    if amount:
        c.execute("UPDATE investments SET status=?, amount=? WHERE invoice_id=? AND investor_wallet=?",
                  (status, amount, invoice_id, investor_wallet))
    else:
        c.execute("UPDATE investments SET status=? WHERE invoice_id=? AND investor_wallet=?",
                  (status, invoice_id, investor_wallet))
    conn.commit()
    conn.close()

def get_recent_activities(wallet, limit=20):
    """Get recent activities for a wallet"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM activity_logs WHERE wallet=? ORDER BY timestamp DESC LIMIT ?",
              (wallet, limit))
    rows = c.fetchall()
    conn.close()
    activities = []
    for row in rows:
        activities.append({
            "id": row[0], "wallet": row[1], "role": row[2], "action": row[3],
            "txid": row[4], "timestamp": row[5]
        })
    return activities

def get_all_activities(limit=50):
    """Get all activities across platform"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT * FROM activity_logs ORDER BY timestamp DESC LIMIT ?", (limit,))
    rows = c.fetchall()
    conn.close()
    activities = []
    for row in rows:
        activities.append({
            "id": row[0], "wallet": row[1], "role": row[2], "action": row[3],
            "txid": row[4], "timestamp": row[5]
        })
    return activities

def get_recent_transactions(wallet, limit=20):
    """Get recent asset transfer transactions for a wallet
    Returns transactions where wallet is either sender or receiver"""
    # Fetch from investments table (has asset transfer info)
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    transactions = []
    
    # Get investments where this wallet is the investor
    c.execute("""
    SELECT invoice_id, investor_wallet, amount, status, timestamp, txid 
    FROM investments 
    WHERE investor_wallet = ? 
    ORDER BY timestamp DESC LIMIT ?
    """, (wallet, limit))
    rows = c.fetchall()
    for row in rows:
        transactions.append({
            "type": "investment",
            "from": row[1],  # investor
            "to": "seller",
            "invoice_id": row[0],
            "amount": row[2],
            "status": row[3],
            "timestamp": row[4],
            "txid": row[5]
        })
    
    # Get retail investments for this wallet
    c.execute("""
    SELECT invoice_id, investor_wallet, fractional_amount, investment_time, txid 
    FROM retail_investments 
    WHERE investor_wallet = ? 
    ORDER BY investment_time DESC LIMIT ?
    """, (wallet, limit))
    rows = c.fetchall()
    for row in rows:
        transactions.append({
            "type": "retail_investment",
            "from": row[1],  # investor
            "to": "seller",
            "invoice_id": row[0],
            "amount": row[2],
            "timestamp": row[3],
            "txid": row[4]
        })
    
    conn.close()
    
    # Sort by timestamp descending and limit results
    transactions.sort(key=lambda x: x['timestamp'], reverse=True)
    return transactions[:limit]

def get_all_transactions(limit=50):
    """Get all asset transfer transactions across platform"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    transactions = []
    
    # Get all investments
    c.execute("""
    SELECT invoice_id, investor_wallet, amount, status, timestamp, txid 
    FROM investments 
    ORDER BY timestamp DESC LIMIT ?
    """, (limit,))
    rows = c.fetchall()
    for row in rows:
        transactions.append({
            "type": "investment",
            "from": row[1],  # investor
            "to": "seller",
            "invoice_id": row[0],
            "amount": row[2],
            "status": row[3],
            "timestamp": row[4],
            "txid": row[5]
        })
    
    # Get all retail investments
    c.execute("""
    SELECT invoice_id, investor_wallet, fractional_amount, investment_time, txid 
    FROM retail_investments 
    ORDER BY investment_time DESC LIMIT ?
    """, (limit,))
    rows = c.fetchall()
    for row in rows:
        transactions.append({
            "type": "retail_investment",
            "from": row[1],
            "to": "seller",
            "invoice_id": row[0],
            "amount": row[2],
            "timestamp": row[3],
            "txid": row[4]
        })
    
    conn.close()
    
    # Sort by timestamp descending and limit
    transactions.sort(key=lambda x: x['timestamp'], reverse=True)
    return transactions[:limit]