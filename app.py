from flask import Flask, request, render_template, session, redirect, url_for, flash, jsonify
import os
import secrets
import uuid
import time
import json
import requests
from datetime import datetime, timezone
from db import (init_db, add_user, get_user_by_wallet, get_user_address, get_user_by_name,
                add_invoice, get_invoices_by_wallet, get_all_invoices, get_invoice_by_id,
                update_invoice_status, log_activity, get_all_activities, add_deposit_request,
                get_deposits_by_wallet, get_all_deposits, add_investment, get_investments_by_wallet,
                update_invoice_txid, update_deposit_status, update_investment, get_recent_activities,
                get_recent_transactions, get_all_transactions)
from config import (RPC_CREDENTIALS, RPC_HOST, CHAIN, ASSET_MAIN, PLATFORM_WALLET, 
                    STREAM_INVOICES, STREAM_ACTIVITY, STREAM_PAYMENTS, STREAM_INVESTMENTS, 
                    STREAM_DEPOSITS, STREAM_FEES, STREAM_BIDS, STREAM_RETAIL, STREAM_REPAYMENTS, ALL_STREAMS)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)

# Platform credentials - use blockchain address from config
PLATFORM_PASSWORD = os.environ.get("PLATFORM_PASSWORD")  # platform login is off if unset

# Initialize Multichain connection using raw JSON-RPC (no 'savoir' dependency)
mc = None
try:
    rpc = RPC_CREDENTIALS.get("genesis", {})
    rpc_user = rpc.get("rpcuser")
    rpc_pass = rpc.get("rpcpassword")
    rpc_port = rpc.get("rpcport")
    rpc_url = f"http://{RPC_HOST}:{rpc_port}"

    class RpcClient:
        def __init__(self, url, auth):
            self.url = url
            self.auth = auth
            self.headers = {"content-type": "application/json"}

        def call(self, method, params=None):
            payload = {"jsonrpc": "1.0", "id": "rpc", "method": method, "params": params or []}
            resp = requests.post(self.url, json=payload, auth=self.auth, headers=self.headers, timeout=10)
            resp.raise_for_status()
            j = resp.json()
            if j.get("error"):
                raise Exception(j["error"])
            return j.get("result")

        def __getattr__(self, name):
            def _fn(*params):
                return self.call(name, list(params))
            return _fn

    mc = RpcClient(rpc_url, (rpc_user, rpc_pass))

    # Quick connectivity test
    try:
        info = mc.getinfo()
        print("[OK] Multichain RPC connected:", info if info else "OK")
    except Exception as _e:
        print("[WARN] Multichain RPC call failed during init:", _e)
        mc = None

except Exception as e:
    print("[WARN] Failed to initialize Multichain RPC client:", e)
    mc = None
# Initialize DB
init_db()

def generate_invoice_id():
    return "INV_" + uuid.uuid4().hex[:8].upper()

def format_timestamp(ts):
    """Convert Unix timestamp to formatted datetime string (YYYY-MM-DD HH:MM:SS)"""
    if ts is None:
        return "N/A"
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except:
        return "N/A"

def get_username_for_wallet(wallet):
    """Lookup username for a given wallet address"""
    user = get_user_by_wallet(wallet)
    return user if user else "Unknown"

# Jinja2 filter for templates
app.jinja_env.filters['timestamp'] = format_timestamp

# Authentication decorators - MUST be defined before routes that use them
def login_required(f):
    def decorated_function(*args, **kwargs):
        if 'wallet' not in session:
            return redirect(url_for('login_page'))
        return f(*args, **kwargs)
    decorated_function.__name__ = f.__name__
    return decorated_function

def role_required(role):
    def decorator(f):
        def decorated_function(*args, **kwargs):
            if session.get('role') != role:
                flash('Unauthorized access')
                return redirect(url_for('login_page'))
            return f(*args, **kwargs)
        decorated_function.__name__ = f.__name__
        return decorated_function
    return decorator

# Flask API endpoint for wallet lookup
@app.route("/api/lookup_wallet/<wallet>")
def api_lookup_wallet(wallet):
    """API endpoint to lookup username for wallet"""
    username = get_username_for_wallet(wallet)
    return jsonify({"wallet": wallet, "username": username})

# ---------------- Critical Multichain Helper Functions -----------------

def get_blockchain_timestamp():
    """Fetches the current block time (blocktime)."""
    if not mc:
        return int(time.time())  # Fallback to system time
    try:
        info = mc.getinfo()
        if 'blocks' in info and info['blocks'] > 0:
            block_hash = mc.getblockhash(info['blocks'])
            block = mc.getblock(block_hash)
            return block.get('time', int(time.time()))
        return int(time.time())
    except Exception as e:
        print(f"Error getting blockchain timestamp: {e}")
        return int(time.time())

def get_asset_balance(wallet_address):
    """Checks the balance for the single asset, 'usd'."""
    if not mc:
        return 0.0
    try:
        # getaddressbalances fixes the issue of empty results
        balances = mc.getaddressbalances(wallet_address, 0, False)
        for balance in balances:
            # Check only for ASSET_MAIN ("usd")
            if balance.get('name') == ASSET_MAIN:
                return balance.get('qty', 0.0)
        return 0.0
    except Exception as e:
        print(f"Error getting asset balance for {wallet_address}: {e}")
        return 0.0

def publish_to_stream(stream_name, key, data):
    """
    Publishes data using PLATFORM_WALLET (Fixes permission error).
    Includes wallet, role, action, and blockchain timestamp.
    """
    if not mc:
        print(f"⚠️ Cannot publish to {stream_name}: Multichain not connected")
        return None
    
    try:
        # 1. Add required metadata to data dictionary
        enhanced_data = {
            **data,
            "blockchain_timestamp": get_blockchain_timestamp(),
            "published_by": PLATFORM_WALLET,
            "stream": stream_name,
            "key": key
        }
        
        # 2. Convert data to hex
        hex_data = json.dumps(enhanced_data).encode('utf-8').hex()
        
        # 3. Execute: txid = mc.publishfrom(PLATFORM_WALLET, stream_name, key, hex_data)
        txid = mc.publishfrom(PLATFORM_WALLET, stream_name, key, hex_data)
        
        print(f"✅ Published to {stream_name} with key {key}: {txid}")
        return txid
        
    except Exception as e:
        print(f"❌ Error publishing to {stream_name}: {e}")
        return None

def log_activity(action, wallet, role, related_txid=None, details=""):
    """Publishes a record to the STREAM_ACTIVITY using publish_to_stream."""
    if not mc:
        return None
        
    try:
        # Build payload containing all required fields including related_txid
        unique_key = f"{wallet}_{int(time.time())}"
        activity_data = {
            "wallet": wallet,
            "role": role,
            "action": action,
            "related_txid": related_txid,
            "details": details,
            "timestamp": get_blockchain_timestamp()
        }
        
        # Use mc.publishfrom(PLATFORM_WALLET, STREAM_ACTIVITY, unique_key, hex_data)
        hex_data = json.dumps(activity_data).encode('utf-8').hex()
        activity_txid = mc.publishfrom(PLATFORM_WALLET, STREAM_ACTIVITY, unique_key, hex_data)
        
        # Also log to database
        log_activity_db(wallet, role, action, activity_txid)
        
        return activity_txid
        
    except Exception as e:
        print(f"❌ Error logging activity: {e}")
        return None

def log_activity_db(wallet, role, action, txid=None):
    """Database logging wrapper"""
    from db import log_activity as db_log_activity
    db_log_activity(wallet, role, action, txid)

def grant_permissions_to_user(wallet, role):
    """Grants role-specific permissions according to business requirements.
    
    All roles get: connect, send, receive
    Seller: read for invoices, payments, activity
    Buyer: read for invoices, deposits, activity
    Investor: read for invoices, investments, deposits, activity
    """
    if not mc:
        print(f"⚠️ Cannot grant permissions to {wallet}: Multichain not connected")
        return None
    
    try:
        print(f"\n[DEBUG] Granting permissions for role '{role}' to {wallet}")
        
        # All roles get: connect, send, receive (no write permissions)
        # Using grant() instead of granttoaddress()
        print(f"[DEBUG] Granting connect,send,receive to {wallet}")
        txid = mc.grant(wallet, "connect,send,receive")
        print(f"✅ Granted connect,send,receive to {wallet}: {txid}")
        
        # Grant role-specific stream READ permissions (NO write permissions)
        if role == "seller":
            # Seller: read for invoices, payments, activity
            streams_to_read = [STREAM_INVOICES, STREAM_PAYMENTS, STREAM_ACTIVITY]
            print(f"[DEBUG] Granting read access to streams: {streams_to_read}")
            for stream in streams_to_read:
                try:
                    mc.subscribe(stream, False)
                    print(f"[DEBUG] Subscribed {wallet} to {stream}")
                except Exception as e:
                    print(f"⚠️ Could not subscribe to {stream}: {e}")
                    
        elif role == "buyer":
            # Buyer: read for invoices, deposits, activity
            streams_to_read = [STREAM_INVOICES, STREAM_DEPOSITS, STREAM_ACTIVITY]
            print(f"[DEBUG] Granting read access to streams: {streams_to_read}")
            for stream in streams_to_read:
                try:
                    mc.subscribe(stream, False)
                    print(f"[DEBUG] Subscribed {wallet} to {stream}")
                except Exception as e:
                    print(f"⚠️ Could not subscribe to {stream}: {e}")
                    
        elif role == "investor":
            # Investor: read for invoices, investments, deposits, activity
            streams_to_read = [STREAM_INVOICES, STREAM_INVESTMENTS, STREAM_DEPOSITS, STREAM_ACTIVITY]
            print(f"[DEBUG] Granting read access to streams: {streams_to_read}")
            for stream in streams_to_read:
                try:
                    mc.subscribe(stream, False)
                    print(f"[DEBUG] Subscribed {wallet} to {stream}")
                except Exception as e:
                    print(f"⚠️ Could not subscribe to {stream}: {e}")
        
        print(f"[DEBUG] Permission grant completed for {wallet} ({role})")
        return txid  # Return permission TXID
        
    except Exception as e:
        print(f"❌ Error granting permissions to {wallet}: {e}")
        import traceback
        traceback.print_exc()
        return None

# ...existing code...
def create_blockchain_wallet():
    """Create new blockchain wallet address using RPC."""
    if not mc:
        print("⚠️ Cannot create wallet: Multichain not connected (mc is None)")
        return None
    try:
        print("[DEBUG] Calling mc.getnewaddress()")
        address = mc.getnewaddress()
        print(f"✅ Created new wallet address: {address}")
        return address
    except Exception as e:
        print(f"❌ Error creating wallet: {e}")
        import traceback
        traceback.print_exc()
        return None
# ...existing code...

def send_asset(from_address, to_address, asset, amount):
    """Send asset from one address to another"""
    if not mc:
        print("⚠️ Cannot send asset: Multichain not connected")
        return None
    try:
        txid = mc.sendassetfrom(from_address, to_address, asset, amount)
        print(f"✅ Sent {amount} {asset} from {from_address} to {to_address}: {txid}")
        return txid
    except Exception as e:
        print(f"❌ Error sending asset: {e}")
        return None

# ----------------- Authentication Routes -----------------
@app.route("/")
def login_page():
    return render_template("login.html", platform_address=PLATFORM_WALLET)

@app.route("/login", methods=["POST"])
def login():
    wallet = request.form.get("wallet")
    password = request.form.get("password")

    # Platform login - use blockchain address from config
    if wallet == PLATFORM_WALLET and PLATFORM_PASSWORD and password == PLATFORM_PASSWORD:
        session["role"] = "platform"
        session["wallet"] = PLATFORM_WALLET
        session["name"] = "Platform Admin"
        
        # Log platform login to blockchain
        login_data = {
            "wallet": PLATFORM_WALLET,
            "role": "platform",
            "action": "login",
            "login_time": datetime.now(timezone.utc).isoformat()
        }
        txid = publish_to_stream(STREAM_ACTIVITY, f"login_{PLATFORM_WALLET}_{int(time.time())}", login_data)
        log_activity_db(PLATFORM_WALLET, "platform", "Platform login", txid)
        return redirect(url_for('platform_dashboard'))

    user = get_user_by_wallet(wallet)
    if not user or user["password"] != password:
        flash("Invalid credentials")
        return redirect(url_for('login_page'))

    session["role"] = user["role"]
    session["wallet"] = wallet
    session["name"] = user["name"]
    
    # Log user login to blockchain
    login_data = {
        "wallet": wallet,
        "role": user["role"],
        "action": "login",
        "login_time": datetime.now(timezone.utc).isoformat(),
        "user_name": user["name"]
    }
    txid = publish_to_stream(STREAM_ACTIVITY, f"login_{wallet}_{int(time.time())}", login_data)
    log_activity_db(wallet, user["role"], f"{user['role']} login", txid)
    
    # Redirect to appropriate dashboard
    if user["role"] == "seller":
        return redirect(url_for('seller_dashboard'))
    elif user["role"] == "buyer":
        return redirect(url_for('buyer_dashboard'))
    elif user["role"] == "investor":
        return redirect(url_for('investor_dashboard'))
    else:
        return redirect(url_for('login_page'))

@app.route("/logout")
def logout():
    if 'wallet' in session:
        # Log logout to blockchain
        logout_data = {
            "wallet": session['wallet'],
            "role": session.get('role', 'unknown'),
            "action": "logout",
            "logout_time": datetime.now(timezone.utc).isoformat()
        }
        txid = publish_to_stream(STREAM_ACTIVITY, f"logout_{session['wallet']}_{int(time.time())}", logout_data)
        log_activity_db(session['wallet'], session.get('role', 'unknown'), "Logout", txid)
    session.clear()
    return redirect(url_for('login_page'))

@app.route("/signup", methods=["POST"])
def signup():
    """Public user registration endpoint"""
    name = request.form.get("name")
    role = request.form.get("role")
    password = request.form.get("password")
    confirm_password = request.form.get("confirm_password")

    # Validate all fields are provided
    if not all([name, role, password, confirm_password]):
        flash("All fields are required")
        return redirect(url_for('login_page'))

    # Validate role is one of the allowed roles
    if role not in ["seller", "buyer", "investor"]:
        flash("Invalid role selected")
        return redirect(url_for('login_page'))

    # Validate passwords match
    if password != confirm_password:
        flash("Passwords do not match")
        return redirect(url_for('login_page'))

    # Create blockchain wallet address
    print(f"\n[SIGNUP] Starting user registration for {name}")
    wallet = create_blockchain_wallet()
    print(f"[SIGNUP] Wallet created: {wallet}")
    if not wallet:
        flash("Failed to create blockchain wallet. Please try again.")
        return redirect(url_for('login_page'))
    
    # Grant permissions to new wallet
    print(f"[SIGNUP] Granting permissions to {wallet}")
    perm_txid = grant_permissions_to_user(wallet, role)
    print(f"[SIGNUP] Permission TXID: {perm_txid}")
    if not perm_txid:
        flash("Failed to grant permissions. Please try again.")
        return redirect(url_for('login_page'))
    
    # Add user to database
    print(f"[SIGNUP] Adding user to database")
    add_user(name, role, password, wallet)
    
    # Log user registration to blockchain
    user_signup_data = {
        "wallet": wallet,
        "role": role,
        "action": "user_signup",
        "username": name,
        "signup_time": datetime.now(timezone.utc).isoformat(),
        "permission_txid": perm_txid
    }
    
    print(f"[SIGNUP] Publishing to blockchain")
    txid = publish_to_stream(STREAM_ACTIVITY, f"signup_{wallet}", user_signup_data)
    log_activity_db(wallet, role, f"User account created via signup", txid)
    
    success_msg = f"✅ Account created successfully! Your wallet: {wallet}"
    flash(success_msg)
    print(f"[SIGNUP] User registration complete: {success_msg}")
    
    return redirect(url_for('login_page'))

# ----------------- Platform Routes -----------------
@app.route("/platform")
@login_required
@role_required("platform")
def platform_dashboard():
    activities = get_all_activities()
    invoices = get_all_invoices()
    deposits = get_all_deposits()
    # Calculate total fees: 0.1% of all completed/settled invoices
    total_fees = sum(inv['amount'] * 0.001 for inv in invoices if inv['status'] == 'Completed')
    
    # Get platform balance
    platform_balance = get_asset_balance(PLATFORM_WALLET)
    
    # Get recent transactions
    recent_transactions = get_all_transactions(limit=10)
    
    return render_template("platform_dashboard.html",
                           activities=activities,
                           invoices=invoices,
                           deposits=deposits,
                           total_fees=total_fees,
                           platform_balance=platform_balance,
                           platform_address=PLATFORM_WALLET,
                           recent_transactions=recent_transactions)

@app.route("/create_user", methods=["GET", "POST"])
def create_user_redirect():
    """Redirect to platform create_user if logged in as platform, else redirect to login"""
    if session.get('role') == 'platform':
        return redirect(url_for('platform_create_user'))
    else:
        flash("Only platform admins can create users")
        return redirect(url_for('login_page'))

@app.route("/platform/create_user", methods=["GET", "POST"])
@login_required
@role_required("platform")
def platform_create_user():
    if request.method == "POST":
        name = request.form.get("name")
        role = request.form.get("role")
        password = request.form.get("password")

        if not all([name, role, password]):
            flash("All fields are required")
            return render_template("create_user.html")

        if get_user_by_name(name):
            flash("User already exists")
            return render_template("create_user.html")

        # Create blockchain wallet address
        print(f"\n[CREATE_USER] Starting user creation for {name}")
        wallet = create_blockchain_wallet()
        print(f"[CREATE_USER] Wallet created: {wallet}")
        if not wallet:
            flash("Failed to create blockchain wallet")
            return render_template("create_user.html")
        
        # Grant permissions to new wallet
        print(f"[CREATE_USER] Granting permissions to {wallet}")
        perm_txid = grant_permissions_to_user(wallet, role)
        print(f"[CREATE_USER] Permission TXID: {perm_txid}")
        if not perm_txid:
            flash("Failed to grant permissions to new wallet")
            return render_template("create_user.html")
        
        # Add user to database
        print(f"[CREATE_USER] Adding user to database")
        add_user(name, role, password, wallet)
        
        # Log user creation to blockchain
        user_creation_data = {
            "wallet": session['wallet'],
            "role": "platform",
            "action": "create_user",
            "new_user": {
                "name": name,
                "role": role,
                "wallet": wallet
            },
            "creation_time": datetime.now(timezone.utc).isoformat(),
            "permission_txid": perm_txid
        }
        
        print(f"[CREATE_USER] Publishing to blockchain")
        txid = publish_to_stream(STREAM_ACTIVITY, f"create_user_{wallet}", user_creation_data)
        log_activity_db(session['wallet'], "platform", f"Created user {name} ({role}) with wallet {wallet}", txid)
        
        success_msg = f"✅ User '{name}' created successfully!\n\nWallet Address: {wallet}\nRole: {role}\nTransaction ID: {txid}"
        flash(success_msg)
        print(f"[CREATE_USER] User creation complete: {success_msg}")
        
        return redirect(url_for('platform_dashboard'))

    return render_template("create_user.html")

# ----------------- Seller Routes -----------------
@app.route("/seller")
@login_required
@role_required("seller")
def seller_dashboard():
    invoices = get_invoices_by_wallet(session['wallet'])
    seller_balance = get_asset_balance(session['wallet'])
    
    # Get recent transactions and activities
    recent_transactions = get_recent_transactions(session['wallet'], limit=10)
    recent_activities = get_recent_activities(session['wallet'], limit=10)
    
    return render_template("seller_dashboard.html", invoices=invoices, balance=seller_balance,
                         recent_transactions=recent_transactions, recent_activities=recent_activities)

@app.route("/create_invoice", methods=["GET", "POST"])
@login_required
@role_required("seller")
def create_invoice():
    if request.method == "POST":
        buyer_wallet = request.form.get("buyer_wallet")
        amount = float(request.form.get("amount"))
        details = request.form.get("details")
        payment_date = request.form.get("payment_date")
        period_days = int(request.form.get("period_days"))
        
        invoice_id = generate_invoice_id()
        
        # Create invoice record for blockchain
        invoice_data = {
            "wallet": session['wallet'],
            "role": "seller",
            "action": "create_invoice",
            "invoice": {
                "invoice_id": invoice_id,
                "seller_wallet": session['wallet'],
                "buyer_wallet": buyer_wallet,
                "amount": amount,
                "details": details,
                "payment_date": payment_date,
                "period_days": period_days,
                "status": "created"
            },
            "created_time": datetime.now(timezone.utc).isoformat()
        }
        
        # Publish to blockchain invoices stream
        txid = publish_to_stream(STREAM_INVOICES, invoice_id, invoice_data)
        
        if txid:
            # Add to database with txid
            add_invoice(invoice_id, session['wallet'], buyer_wallet, amount, details, period_days, payment_date, "created", txid)
            log_activity_db(session['wallet'], "seller", f"Created invoice {invoice_id} for ${amount}", txid)
            flash(f"Invoice {invoice_id} created successfully (TXID: {txid})")
        else:
            flash("Failed to create invoice on blockchain")
        
        return redirect(url_for('seller_dashboard'))
    
    return redirect(url_for('seller_dashboard'))

@app.route("/seller_invoices")
@login_required
@role_required("seller")
def seller_invoices():
    invoices = get_invoices_by_wallet(session['wallet'])
    return render_template("seller_dashboard.html", invoices=invoices)

@app.route("/select_financing/<invoice_id>", methods=["POST"])
@login_required
@role_required("seller")
def select_financing(invoice_id):
    """Seller selects financing model for an invoice"""
    invoice = get_invoice_by_id(invoice_id)
    if not invoice or invoice['seller_wallet'] != session['wallet']:
        flash("Invoice not found or unauthorized")
        return redirect(url_for('seller_dashboard'))
    
    if invoice['status'] != "Financing Available":
        flash("Invoice must be approved by buyer before selecting financing")
        return redirect(url_for('seller_dashboard'))
    
    financing_type = int(request.form.get("financing_type"))
    
    if financing_type == 1:
        # Model 1: Fixed Investors (Fixed Discount Rate)
        discount_rate = request.form.get("model1_rate")
        if not discount_rate:
            flash("Please enter a discount rate for Model 1")
            return redirect(url_for('seller_dashboard'))
        
        discount_rate = float(discount_rate)
        
        from db import update_invoice_financing
        update_invoice_financing(invoice_id, financing_type=1, discount_rate=discount_rate, 
                                 status="Awaiting Investor Funding")
        
        financing_data = {
            "wallet": session['wallet'],
            "role": "seller",
            "action": "select_financing",
            "invoice_id": invoice_id,
            "financing_type": 1,
            "model_name": "Fixed Investors",
            "discount_rate": discount_rate,
            "selection_time": datetime.now(timezone.utc).isoformat()
        }
        
    elif financing_type == 2:
        # Model 2: Selected Investors (Bidding)
        bidding_period_hours = request.form.get("model2_hours")
        if not bidding_period_hours:
            bidding_period_hours = 24
        else:
            bidding_period_hours = int(bidding_period_hours)
        
        bidding_period_end = int(datetime.now(timezone.utc).timestamp()) + (bidding_period_hours * 3600)
        
        from db import update_invoice_financing
        update_invoice_financing(invoice_id, financing_type=2, bidding_period_end=bidding_period_end, 
                                 status="Open for Bidding")
        
        financing_data = {
            "wallet": session['wallet'],
            "role": "seller",
            "action": "select_financing",
            "invoice_id": invoice_id,
            "financing_type": 2,
            "model_name": "Selected Investors (Bidding)",
            "bidding_period_hours": bidding_period_hours,
            "bidding_period_end": bidding_period_end,
            "selection_time": datetime.now(timezone.utc).isoformat()
        }
        
    elif financing_type == 3:
        # Model 3: Open Bidding
        bidding_period_hours = request.form.get("model3_hours")
        if not bidding_period_hours:
            bidding_period_hours = 48
        else:
            bidding_period_hours = int(bidding_period_hours)
        
        bidding_period_end = int(datetime.now(timezone.utc).timestamp()) + (bidding_period_hours * 3600)
        
        from db import update_invoice_financing
        update_invoice_financing(invoice_id, financing_type=3, bidding_period_end=bidding_period_end, 
                                 status="Open for Bidding")
        
        financing_data = {
            "wallet": session['wallet'],
            "role": "seller",
            "action": "select_financing",
            "invoice_id": invoice_id,
            "financing_type": 3,
            "model_name": "Open Bidding",
            "bidding_period_hours": bidding_period_hours,
            "bidding_period_end": bidding_period_end,
            "selection_time": datetime.now(timezone.utc).isoformat()
        }
        
    elif financing_type == 4:
        # Model 4: Retail Investors (Fractional)
        discount_rate = request.form.get("model4_rate")
        if not discount_rate:
            flash("Please enter a discount rate for Model 4")
            return redirect(url_for('seller_dashboard'))
        
        discount_rate = float(discount_rate)
        
        from db import update_invoice_financing
        update_invoice_financing(invoice_id, financing_type=4, discount_rate=discount_rate, 
                                 status="Open for Fractional Investment")
        
        financing_data = {
            "wallet": session['wallet'],
            "role": "seller",
            "action": "select_financing",
            "invoice_id": invoice_id,
            "financing_type": 4,
            "model_name": "Retail Investors (Fractional)",
            "discount_rate": discount_rate,
            "selection_time": datetime.now(timezone.utc).isoformat()
        }
    else:
        flash("Invalid financing type")
        return redirect(url_for('seller_dashboard'))
    
    # Publish to blockchain
    txid = publish_to_stream(STREAM_INVOICES, f"select_financing_{invoice_id}", financing_data)
    
    if txid:
        log_activity_db(session['wallet'], "seller", f"Selected financing Model {financing_type} for invoice {invoice_id}", txid)
        flash(f"✅ Financing Model {financing_type} selected for invoice {invoice_id}")
    else:
        flash("Failed to record financing selection on blockchain")
    
    return redirect(url_for('seller_dashboard'))

# ----------------- Buyer Routes -----------------
@app.route("/buyer")
@login_required
@role_required("buyer")
def buyer_dashboard():
    invoices = get_invoices_by_wallet(session['wallet'])
    pending_invoices = [inv for inv in invoices if inv['status'] == 'created']
    buyer_balance = get_asset_balance(session['wallet'])
    deposits = get_deposits_by_wallet(session['wallet'])
    
    # Get recent transactions and activities
    from db import get_recent_transactions, get_recent_activities
    recent_transactions = get_recent_transactions(session['wallet'], limit=10)
    recent_activities = get_recent_activities(session['wallet'], limit=10)
    
    return render_template("buyer_dashboard.html", invoices=invoices, pending_invoices=pending_invoices, balance=buyer_balance, deposits=deposits,
                         recent_transactions=recent_transactions, recent_activities=recent_activities)

@app.route("/buyer_pending")
@login_required
@role_required("buyer")
def buyer_pending():
    invoices = get_invoices_by_wallet(session['wallet'])
    pending_invoices = [inv for inv in invoices if inv['status'] == 'created']
    buyer_balance = get_asset_balance(session['wallet'])
    deposits = get_deposits_by_wallet(session['wallet'])
    
    # Get recent transactions and activities
    from db import get_recent_transactions, get_recent_activities
    recent_transactions = get_recent_transactions(session['wallet'], limit=10)
    recent_activities = get_recent_activities(session['wallet'], limit=10)
    
    return render_template("buyer_dashboard.html", invoices=invoices, pending_invoices=pending_invoices, balance=buyer_balance, deposits=deposits,
                         recent_transactions=recent_transactions, recent_activities=recent_activities)

@app.route("/approve_invoice/<invoice_id>", methods=["POST"])
@login_required
@role_required("buyer")
def approve_invoice(invoice_id):
    invoice = get_invoice_by_id(invoice_id)
    if invoice and invoice['buyer_wallet'] == session['wallet']:
        # Calculate 1% security deposit from invoice amount
        invoice_amount = float(invoice['amount'])
        security_deposit = invoice_amount * 0.01
        
        # Send security deposit to platform
        deposit_txid = None
        if security_deposit > 0 and PLATFORM_WALLET:
            deposit_txid = send_asset(session['wallet'], PLATFORM_WALLET, ASSET_MAIN, security_deposit)
            if not deposit_txid:
                flash("Failed to send security deposit")
                return redirect(url_for('buyer_dashboard'))
        
        # Create approval record for blockchain
        approval_data = {
            "wallet": session['wallet'],
            "role": "buyer",
            "action": "approve_invoice",
            "invoice_id": invoice_id,
            "invoice_amount": invoice_amount,
            "security_deposit": security_deposit,
            "deposit_txid": deposit_txid,
            "approval_time": datetime.now(timezone.utc).isoformat()
        }
        
        # Publish approval to blockchain stream
        txid = publish_to_stream(STREAM_FEES, f"deposit_received_{invoice_id}", approval_data)
        
        if txid:
            # Update invoice with deposit info and new status
            from db import update_invoice_financing
            update_invoice_financing(invoice_id, status="Financing Available", 
                                    deposit_amount=security_deposit)
            
            # Also update txid for the invoice
            from db import update_invoice_txid
            update_invoice_txid(invoice_id, txid)
            
            log_activity_db(session['wallet'], "buyer", f"Approved invoice {invoice_id} with 1% security deposit ${security_deposit:.2f}", txid)
            flash(f"✅ Invoice {invoice_id} approved! 1% security deposit (${security_deposit:.2f}) sent. Ready for financing selection.")
        else:
            flash("Failed to record approval on blockchain")
    else:
        flash("Invoice not found or unauthorized")
    return redirect(url_for('buyer_dashboard'))

@app.route("/reject_invoice/<invoice_id>", methods=["POST"])
@login_required
@role_required("buyer")
def reject_invoice(invoice_id):
    invoice = get_invoice_by_id(invoice_id)
    if invoice and invoice['buyer_wallet'] == session['wallet']:
        
        # Create rejection record for blockchain
        rejection_data = {
            "wallet": session['wallet'],
            "role": "buyer",
            "action": "reject_invoice",
            "invoice_id": invoice_id,
            "rejection_time": datetime.now(timezone.utc).isoformat(),
            "reason": "Buyer rejected"
        }
        
        # Publish rejection to blockchain
        txid = publish_to_stream(STREAM_PAYMENTS, f"reject_{invoice_id}", rejection_data)
        
        if txid:
            update_invoice_status(invoice_id, "rejected")
            log_activity_db(session['wallet'], "buyer", f"Rejected invoice {invoice_id}", txid)
            flash(f"Invoice {invoice_id} rejected (TXID: {txid})")
        else:
            flash("Failed to reject invoice on blockchain")
    else:
        flash("Invoice not found or unauthorized")
    return redirect(url_for('buyer_dashboard'))


# ----------------- Investor Routes -----------------
@app.route("/investor")
@login_required
@role_required("investor")
def investor_dashboard():
    all_invoices = get_all_invoices()
    available_invoices = [inv for inv in all_invoices if inv.get('status') in ['Awaiting Investor Funding', 'Open for Bidding', 'Open for Fractional Investment', 'Funded']]
    my_deposits = get_deposits_by_wallet(session['wallet'])
    my_investments = get_investments_by_wallet(session['wallet'])
    
    # Get investor balance
    investor_balance = get_asset_balance(session['wallet'])
    
    # Get recent transactions and activities
    recent_transactions = get_recent_transactions(session['wallet'], limit=10)
    recent_activities = get_recent_activities(session['wallet'], limit=10)
    
    return render_template("investor_dahboard.html", 
                         invoices=available_invoices, 
                         deposits=my_deposits,
                         investments=my_investments,
                         balance=investor_balance,
                         recent_transactions=recent_transactions,
                         recent_activities=recent_activities)

@app.route("/submit_bid/<invoice_id>", methods=["POST"])
@login_required
@role_required("investor")
def submit_bid(invoice_id):
    """Investor submits a bid for Models 2 & 3 - with immediate escrow deduction"""
    invoice = get_invoice_by_id(invoice_id)
    if not invoice:
        flash("Invoice not found")
        return redirect(url_for('investor_dashboard'))
    
    # Check if invoice is open for bidding
    if invoice['status'] != "Open for Bidding":
        flash("This invoice is not currently open for bidding")
        return redirect(url_for('investor_dashboard'))
    
    # Check if bidding period has ended
    bidding_period_end = invoice.get('bidding_period_end')
    if bidding_period_end and int(datetime.now(timezone.utc).timestamp()) > bidding_period_end:
        flash("Bidding period has ended for this invoice")
        return redirect(url_for('investor_dashboard'))
    
    discount_rate = float(request.form.get("discount_rate"))
    invoice_amount = float(invoice['amount'])
    
    # Validate discount rate
    if discount_rate <= 0 or discount_rate >= 100:
        flash("Discount rate must be between 0 and 100")
        return redirect(url_for('investor_dashboard'))
    
    # === BIDDING AUTO-DEDUCTION ===
    # Calculate amount to deduct: invoice_amount - discount
    # The investor keeps this amount if they win (minus platform fee)
    # This is held in escrow with platform
    discount_amount = invoice_amount * (discount_rate / 100)
    bid_amount = invoice_amount - discount_amount
    
    # Send bid amount from investor to platform (escrow)
    deduction_txid = send_asset(session['wallet'], PLATFORM_WALLET, ASSET_MAIN, bid_amount)
    
    if not deduction_txid:
        flash(f"Failed to deduct ${bid_amount:.2f} for bid escrow. Bid not submitted.")
        return redirect(url_for('investor_dashboard'))
    
    # Record bid in blockchain
    bid_data = {
        "wallet": session['wallet'],
        "role": "investor",
        "action": "submit_bid",
        "invoice_id": invoice_id,
        "investor_wallet": session['wallet'],
        "discount_rate": discount_rate,
        "bid_amount": bid_amount,
        "escrow_txid": deduction_txid,
        "bid_time": datetime.now(timezone.utc).isoformat()
    }
    
    # Publish bid to blockchain
    txid = publish_to_stream(STREAM_BIDS, f"bid_{invoice_id}_{session['wallet']}", bid_data)
    
    if txid:
        # Store bid in database
        from db import add_bid
        bid_time = int(datetime.now(timezone.utc).timestamp())
        add_bid(invoice_id, session['wallet'], discount_rate, bid_time, txid)
        
        log_activity_db(session['wallet'], "investor", f"Submitted bid on invoice {invoice_id} at {discount_rate}% discount with ${bid_amount:.2f} escrow deducted", txid)
        flash(f"✅ Bid submitted at {discount_rate}% discount!\n${bid_amount:.2f} held in escrow (will be refunded if you don't win)")
    else:
        flash("Bid recorded locally but failed to publish to blockchain")
    
    return redirect(url_for('investor_dashboard'))

@app.route("/invest/<invoice_id>", methods=["POST"])
@login_required
@role_required("investor")
def invest(invoice_id):
    invoice = get_invoice_by_id(invoice_id)
    if invoice and invoice['status'] == 'approved':
        
        # Create investment record for blockchain
        investment_data = {
            "wallet": session['wallet'],
            "role": "investor",
            "action": "invest",
            "investment": {
                "invoice_id": invoice_id,
                "investor_wallet": session['wallet'],
                "amount": invoice['amount'],
                "seller_wallet": invoice['seller_wallet'],
                "buyer_wallet": invoice['buyer_wallet']
            },
            "investment_time": datetime.now(timezone.utc).isoformat()
        }
        
        # Publish investment to blockchain
        txid = publish_to_stream(STREAM_INVESTMENTS, f"invest_{invoice_id}", investment_data)
        
        if txid:
            # Update invoice status and add investment record
            update_invoice_status(invoice_id, "funded")
            add_investment(session['wallet'], invoice_id, invoice['amount'], "active", txid)
            log_activity_db(session['wallet'], "investor", f"Invested in invoice {invoice_id} for ${invoice['amount']}", txid)
            flash(f"Successfully invested in invoice {invoice_id} (TXID: {txid})")
        else:
            flash("Failed to record investment on blockchain")
    else:
        flash("Invoice not available for investment")
    return redirect(url_for('investor_dashboard'))

@app.route("/investor_deposits")
@login_required
@role_required("investor")
def investor_deposits():
    deposits = get_deposits_by_wallet(session['wallet'])
    return render_template("investor_dahboard.html", deposits=deposits)

@app.route("/fund_invoice_fixed/<invoice_id>", methods=["POST"])
@login_required
@role_required("investor")
def fund_invoice_fixed(invoice_id):
    """Investor funds an invoice with fixed amount (Models 1, 2, 3)"""
    invoice = get_invoice_by_id(invoice_id)
    if not invoice:
        flash("Invoice not found")
        return redirect(url_for('investor_dashboard'))
    
    # Check invoice status and financing type
    financing_type = invoice.get('financing_type')
    if financing_type not in [1, 2, 3]:
        flash("This invoice does not support fixed funding")
        return redirect(url_for('investor_dashboard'))
    
    if invoice['status'] not in ["Awaiting Investor Funding"]:
        flash("This invoice is not ready for funding")
        return redirect(url_for('investor_dashboard'))
    
    # Get discount rate and calculate funded amount
    discount_rate = invoice.get('discount_rate')
    invoice_amount = float(invoice['amount'])
    funded_amount = invoice_amount * (1 - discount_rate / 100)
    
    # Send funded amount from investor to seller
    txid = send_asset(session['wallet'], invoice['seller_wallet'], ASSET_MAIN, funded_amount)
    
    if not txid:
        flash("Failed to send funds to seller")
        return redirect(url_for('investor_dashboard'))
    
    # Update invoice with winning investor and funded status
    from db import update_invoice_financing
    update_invoice_financing(invoice_id, winning_investor_wallet=session['wallet'], 
                             funded_amount=funded_amount, status="Funded")
    
    # Create investment record for blockchain
    investment_data = {
        "wallet": session['wallet'],
        "role": "investor",
        "action": "fund_invoice_fixed",
        "invoice_id": invoice_id,
        "investor_wallet": session['wallet'],
        "seller_wallet": invoice['seller_wallet'],
        "invoice_amount": invoice_amount,
        "discount_rate": discount_rate,
        "funded_amount": funded_amount,
        "funding_time": datetime.now(timezone.utc).isoformat(),
        "funding_txid": txid
    }
    
    # Publish to blockchain
    blockchain_txid = publish_to_stream(STREAM_INVESTMENTS, f"fund_{invoice_id}_{session['wallet']}", investment_data)
    
    if blockchain_txid:
        log_activity_db(session['wallet'], "investor", f"Funded invoice {invoice_id} with ${funded_amount:.2f} at {discount_rate}% discount", blockchain_txid)
        flash(f"✅ Invoice {invoice_id} funded successfully with ${funded_amount:.2f}")
    else:
        flash("Funds sent but failed to record on blockchain")
    
    return redirect(url_for('investor_dashboard'))

@app.route("/fund_fraction/<invoice_id>", methods=["POST"])
@login_required
@role_required("investor")
def fund_fraction(invoice_id):
    """Investor funds a fractional amount for Model 4 (Retail)"""
    invoice = get_invoice_by_id(invoice_id)
    if not invoice:
        flash("Invoice not found")
        return redirect(url_for('investor_dashboard'))
    
    # Check invoice has Model 4 financing
    financing_type = invoice.get('financing_type')
    if financing_type != 4:
        flash("This invoice does not support fractional funding")
        return redirect(url_for('investor_dashboard'))
    
    if invoice['status'] not in ["Open for Fractional Investment", "Funded"]:
        flash("This invoice is not open for fractional investment")
        return redirect(url_for('investor_dashboard'))
    
    fractional_amount = float(request.form.get("fractional_amount"))
    invoice_amount = float(invoice['amount'])
    
    # Check amount doesn't exceed remaining
    current_funded = invoice.get('funded_amount', 0)
    remaining = invoice_amount - current_funded
    
    if fractional_amount <= 0 or fractional_amount > remaining:
        flash(f"Please enter an amount between $0.01 and ${remaining:.2f}")
        return redirect(url_for('investor_dashboard'))
    
    # Send fractional amount from investor to seller
    txid = send_asset(session['wallet'], invoice['seller_wallet'], ASSET_MAIN, fractional_amount)
    
    if not txid:
        flash("Failed to send funds to seller")
        return redirect(url_for('investor_dashboard'))
    
    # Store retail investment in database
    from db import add_retail_investment, update_invoice_financing
    investment_time = int(datetime.now(timezone.utc).timestamp())
    add_retail_investment(invoice_id, session['wallet'], fractional_amount, 
                         invoice.get('discount_rate'), investment_time, txid)
    
    # Update invoice funded_amount
    new_funded_amount = current_funded + fractional_amount
    new_status = "Funded" if new_funded_amount >= invoice_amount else "Open for Fractional Investment"
    update_invoice_financing(invoice_id, funded_amount=new_funded_amount, status=new_status)
    
    # Create retail investment record for blockchain
    investment_data = {
        "wallet": session['wallet'],
        "role": "investor",
        "action": "fund_fraction",
        "invoice_id": invoice_id,
        "investor_wallet": session['wallet'],
        "seller_wallet": invoice['seller_wallet'],
        "fractional_amount": fractional_amount,
        "discount_rate": invoice.get('discount_rate'),
        "funding_time": datetime.now(timezone.utc).isoformat(),
        "funding_txid": txid
    }
    
    # Publish to blockchain
    blockchain_txid = publish_to_stream(STREAM_RETAIL, f"fraction_{invoice_id}_{session['wallet']}", investment_data)
    
    if blockchain_txid:
        log_activity_db(session['wallet'], "investor", f"Invested ${fractional_amount:.2f} in invoice {invoice_id} (Retail)", blockchain_txid)
        progress = (new_funded_amount / invoice_amount) * 100
        flash(f"✅ Fractional investment of ${fractional_amount:.2f} recorded ({progress:.1f}% funded)")
    else:
        flash("Funds sent but failed to record on blockchain")
    
    return redirect(url_for('investor_dashboard'))

@app.route("/clear_invoice_payment/<invoice_id>", methods=["POST"])
@login_required
@role_required("buyer")
def clear_invoice_payment(invoice_id):
    """Buyer makes final payment to complete invoice"""
    invoice = get_invoice_by_id(invoice_id)
    if not invoice or invoice['buyer_wallet'] != session['wallet']:
        flash("Invoice not found or unauthorized")
        return redirect(url_for('buyer_dashboard'))
    
    # Check invoice is funded
    if invoice['status'] != "Funded":
        flash("Invoice must be fully funded before payment")
        return redirect(url_for('buyer_dashboard'))
    
    invoice_amount = float(invoice['amount'])
    
    # Buyer sends full invoice amount to platform (holds until settlement)
    txid = send_asset(session['wallet'], PLATFORM_WALLET, ASSET_MAIN, invoice_amount)
    
    if not txid:
        flash("Failed to send payment")
        return redirect(url_for('buyer_dashboard'))
    
    # Update invoice status to Paid
    from db import update_invoice_financing
    update_invoice_financing(invoice_id, status="Paid")
    
    # Create payment record for blockchain
    payment_data = {
        "wallet": session['wallet'],
        "role": "buyer",
        "action": "clear_invoice_payment",
        "invoice_id": invoice_id,
        "buyer_wallet": session['wallet'],
        "invoice_amount": invoice_amount,
        "payment_time": datetime.now(timezone.utc).isoformat(),
        "payment_txid": txid
    }
    
    # Publish to blockchain
    blockchain_txid = publish_to_stream(STREAM_PAYMENTS, f"payment_{invoice_id}", payment_data)
    
    if blockchain_txid:
        log_activity_db(session['wallet'], "buyer", f"Cleared payment for invoice {invoice_id} (${invoice_amount:.2f})", blockchain_txid)
        flash(f"✅ Payment of ${invoice_amount:.2f} submitted. Ready for settlement.")
    else:
        flash("Payment sent but failed to record on blockchain")
    
    return redirect(url_for('buyer_dashboard'))

@app.route("/request_deposit", methods=["GET", "POST"])
@login_required
def request_deposit_investor():
    if request.method == "POST":
        amount = float(request.form.get("amount"))
        purpose = request.form.get("purpose")
        
        # Generate unique deposit ID
        deposit_id = f"DEP_{int(time.time())}_{session['wallet'][-8:]}"
        
        # Create deposit request record for blockchain
        deposit_data = {
            "wallet": session['wallet'],
            "role": session.get('role', 'user'),
            "action": "request_deposit",
            "deposit": {
                "deposit_id": deposit_id,
                "wallet": session['wallet'],
                "amount": amount,
                "purpose": purpose,
                "status": "pending"
            },
            "request_time": datetime.now(timezone.utc).isoformat()
        }
        
        # Publish deposit request to blockchain
        txid = publish_to_stream(STREAM_DEPOSITS, deposit_id, deposit_data)
        
        if txid:
            add_deposit_request(session['wallet'], amount, purpose, "pending", txid, deposit_id)
            log_activity_db(session['wallet'], session.get('role', 'user'), f"Requested deposit of ${amount} for {purpose}", txid)
            flash(f"Deposit request for ${amount:.2f} submitted (TXID: {txid})")
        else:
            flash("Failed to submit deposit request to blockchain")
        
        # Redirect based on role
        if session.get('role') == 'investor':
            return redirect(url_for('investor_dashboard'))
        else:
            return redirect(url_for('buyer_dashboard'))
    
    # Redirect to appropriate dashboard for GET requests
    if session.get('role') == 'investor':
        return redirect(url_for('investor_dashboard'))
    else:
        return redirect(url_for('buyer_dashboard'))

# Platform function to approve deposits
@app.route("/approve_deposit/<int:deposit_id>", methods=["POST"])
@login_required
@role_required("platform")
def approve_deposit(deposit_id):
    # Get deposit details from database
    deposits = get_all_deposits()
    deposit = next((d for d in deposits if d['id'] == deposit_id), None)
    
    if deposit and deposit['status'] == 'pending':
        # Send asset to user
        asset_txid = send_asset(PLATFORM_WALLET, deposit['wallet'], ASSET_MAIN, deposit['amount'])
        
        if asset_txid:
            # Create approval record for blockchain
            approval_data = {
                "wallet": session['wallet'],
                "role": "platform",
                "action": "approve_deposit",
                "deposit_approval": {
                    "deposit_id": deposit.get('deposit_id', f"DEP_{deposit_id}"),
                    "wallet": deposit['wallet'],
                    "amount": deposit['amount'],
                    "approved_by": session['wallet'],
                    "asset_txid": asset_txid
                },
                "approval_time": datetime.now(timezone.utc).isoformat()
            }
            
            # Publish approval to blockchain
            txid = publish_to_stream(STREAM_DEPOSITS, f"approve_{deposit.get('deposit_id', deposit_id)}", approval_data)
            
            # Update deposit status in database to mark as approved
            update_deposit_status(deposit_id, "approved", txid)
            log_activity_db(session['wallet'], "platform", f"Approved deposit of ${deposit['amount']} for {deposit['wallet']}", txid)
            flash(f"Deposit approved and ${deposit['amount']} {ASSET_MAIN} sent to {deposit['wallet']} (Asset TXID: {asset_txid}, Record TXID: {txid})")
        else:
            flash("Failed to send asset")
    else:
        flash("Deposit not found or already processed")
    
    return redirect(url_for('platform_dashboard'))

@app.route("/reject_deposit/<int:deposit_id>", methods=["POST"])
@login_required
@role_required("platform")
def reject_deposit(deposit_id):
    # Get deposit details from database
    deposits = get_all_deposits()
    deposit = next((d for d in deposits if d['id'] == deposit_id), None)
    
    if deposit and deposit['status'] == 'pending':
        # Create rejection record for blockchain
        rejection_data = {
            "wallet": session['wallet'],
            "role": "platform",
            "action": "reject_deposit",
            "deposit_rejection": {
                "deposit_id": deposit.get('deposit_id', f"DEP_{deposit_id}"),
                "wallet": deposit['wallet'],
                "amount": deposit['amount'],
                "rejected_by": session['wallet']
            },
            "rejection_time": datetime.now(timezone.utc).isoformat()
        }
        
        # Publish rejection to blockchain
        txid = publish_to_stream(STREAM_DEPOSITS, f"reject_{deposit.get('deposit_id', deposit_id)}", rejection_data)
        
        # Update deposit status in database to mark as rejected
        update_deposit_status(deposit_id, "rejected", txid)
        log_activity_db(session['wallet'], "platform", f"Rejected deposit of ${deposit['amount']} for {deposit['wallet']}", txid)
        flash(f"Deposit request rejected")
    else:
        flash("Deposit not found or already processed")
    
    return redirect(url_for('platform_dashboard'))

# ========== Settlement and Finalization Routes ==========

@app.route("/process_settlement/<invoice_id>", methods=["POST"])
@login_required
@role_required("platform")
def process_settlement(invoice_id):
    """Platform processes settlement: fee distribution, investor payout, deposit refund"""
    invoice = get_invoice_by_id(invoice_id)
    if not invoice:
        flash("Invoice not found")
        return redirect(url_for('platform_dashboard'))
    
    # Check invoice status is Paid
    if invoice['status'] != "Paid":
        flash("Invoice must be paid before settlement")
        return redirect(url_for('platform_dashboard'))
    
    invoice_amount = float(invoice['amount'])
    financing_type = invoice.get('financing_type')
    discount_rate = invoice.get('discount_rate', 0)
    
    # === PAYMENT FLOW CALCULATIONS ===
    # Buyer paid to platform: invoice_amount
    # Seller receives: invoice_amount - discount_rate (in currency units, not %)
    # Platform fee: invoice_amount * 0.001 (0.1%)
    # Investor receives: (invoice_amount - discount_rate) - platform_fee
    
    discount_amount = (invoice_amount * discount_rate / 100) if discount_rate else 0
    seller_payout = invoice_amount - discount_amount
    platform_fee = invoice_amount * 0.001
    investor_payout_per_unit = seller_payout - platform_fee
    
    settlement_details = []
    
    # Record platform fee on blockchain
    fee_data = {
        "wallet": session['wallet'],
        "role": "platform",
        "action": "platform_fee",
        "invoice_id": invoice_id,
        "invoice_amount": invoice_amount,
        "platform_fee": platform_fee,
        "fee_time": datetime.now(timezone.utc).isoformat()
    }
    
    fee_txid = publish_to_stream(STREAM_FEES, f"fee_{invoice_id}", fee_data)
    
    if not fee_txid:
        flash("Failed to record platform fee")
        return redirect(url_for('platform_dashboard'))
    
    # === SELLER PAYOUT ===
    # Seller already received payment during funding, but ensure it's recorded
    seller_data = {
        "wallet": session['wallet'],
        "role": "platform",
        "action": "seller_settlement",
        "invoice_id": invoice_id,
        "seller_wallet": invoice['seller_wallet'],
        "seller_payout": seller_payout,
        "settlement_time": datetime.now(timezone.utc).isoformat()
    }
    publish_to_stream(STREAM_PAYMENTS, f"seller_settlement_{invoice_id}", seller_data)
    
    settlement_details.append({
        "type": "seller_payout",
        "seller": invoice['seller_wallet'],
        "payout": seller_payout,
        "note": "Already transferred during funding phase"
    })
    
    # === INVESTOR PAYOUT ===
    # Payout depends on financing type
    if financing_type in [1, 2, 3]:
        # Models 1, 2, 3: Single winning investor
        winning_investor = invoice.get('winning_investor_wallet')
        if winning_investor:
            # Investor receives: seller_payout - platform_fee
            investor_payout = investor_payout_per_unit
            
            # Send payout to investor
            payout_txid = send_asset(PLATFORM_WALLET, winning_investor, ASSET_MAIN, investor_payout)
            
            if payout_txid:
                settlement_details.append({
                    "type": "investor_payout",
                    "investor": winning_investor,
                    "gross_payout": seller_payout,
                    "platform_fee": platform_fee,
                    "net_payout": investor_payout,
                    "txid": payout_txid
                })
    
    elif financing_type == 4:
        # Model 4: Multiple retail investors, proportional distribution
        from db import get_retail_investments_for_invoice
        retail_investments = get_retail_investments_for_invoice(invoice_id)
        total_funded = sum(inv['fractional_amount'] for inv in retail_investments)
        
        for inv in retail_investments:
            if total_funded > 0:
                # Each investor gets proportional share
                proportion = inv['fractional_amount'] / total_funded
                investor_gross = seller_payout * proportion
                investor_fee = platform_fee * proportion
                investor_net = investor_gross - investor_fee
                
                # Send payout to investor
                payout_txid = send_asset(PLATFORM_WALLET, inv['investor_wallet'], ASSET_MAIN, investor_net)
                
                if payout_txid:
                    settlement_details.append({
                        "type": "retail_investor_payout",
                        "investor": inv['investor_wallet'],
                        "fraction": inv['fractional_amount'],
                        "proportion": proportion,
                        "gross_payout": investor_gross,
                        "platform_fee": investor_fee,
                        "net_payout": investor_net,
                        "txid": payout_txid
                    })
    
    # Refund security deposit to buyer
    deposit_refund = float(invoice.get('deposit_amount', 0))
    if deposit_refund > 0:
        refund_txid = send_asset(PLATFORM_WALLET, invoice['buyer_wallet'], ASSET_MAIN, deposit_refund)
        
        if refund_txid:
            settlement_details.append({
                "type": "deposit_refund",
                "buyer": invoice['buyer_wallet'],
                "refund_amount": deposit_refund,
                "txid": refund_txid
            })
            
            # Record refund on blockchain
            refund_data = {
                "wallet": session['wallet'],
                "role": "platform",
                "action": "refund_security_deposit",
                "invoice_id": invoice_id,
                "buyer_wallet": invoice['buyer_wallet'],
                "refund_amount": deposit_refund,
                "refund_time": datetime.now(timezone.utc).isoformat(),
                "refund_txid": refund_txid
            }
            publish_to_stream(STREAM_REPAYMENTS, f"refund_{invoice_id}", refund_data)
    
    # Update invoice to Completed
    from db import update_invoice_financing
    update_invoice_financing(invoice_id, status="Completed")
    
    # Create settlement record for blockchain
    settlement_data = {
        "wallet": session['wallet'],
        "role": "platform",
        "action": "settlement_complete",
        "invoice_id": invoice_id,
        "invoice_amount": invoice_amount,
        "discount_amount": discount_amount,
        "seller_payout": seller_payout,
        "platform_fee": platform_fee,
        "financing_type": financing_type,
        "settlement_details": settlement_details,
        "settlement_time": datetime.now(timezone.utc).isoformat()
    }
    
    settlement_txid = publish_to_stream(STREAM_PAYMENTS, f"settlement_{invoice_id}", settlement_data)
    
    if settlement_txid:
        log_activity_db(session['wallet'], "platform", f"Processed settlement for invoice {invoice_id}: seller=${seller_payout:.2f}, platform_fee=${platform_fee:.2f}", settlement_txid)
        flash(f"✅ Settlement complete for invoice {invoice_id}!\nInvoice: ${invoice_amount:.2f}\nDiscount: ${discount_amount:.2f}\nSeller payout: ${seller_payout:.2f}\nPlatform fee: ${platform_fee:.2f}")
    else:
        flash("Settlement processed but failed to record on blockchain")
    
    return redirect(url_for('platform_dashboard'))

@app.route("/check_bidding_ends", methods=["POST"])
@login_required
@role_required("platform")
def check_bidding_ends():
    """Platform checks for ended bidding periods, selects winners, refunds losers"""
    from db import get_invoices_by_status, get_bids_for_invoice, update_invoice_financing
    
    # Find all invoices still in bidding phase
    open_bidding_invoices = get_invoices_by_status("Open for Bidding")
    
    winners_count = 0
    current_time = int(datetime.now(timezone.utc).timestamp())
    
    for invoice in open_bidding_invoices:
        bidding_period_end = invoice.get('bidding_period_end')
        
        # Check if bidding period has ended
        if bidding_period_end and current_time > bidding_period_end:
            invoice_id = invoice['invoice_id']
            invoice_amount = float(invoice['amount'])
            
            # Get all bids for this invoice
            bids = get_bids_for_invoice(invoice_id)
            
            if bids:
                # Find winning bid (highest discount rate = best for seller/buyer)
                winning_bid = max(bids, key=lambda b: b['discount_rate'])
                winning_investor = winning_bid['investor_wallet']
                winning_discount = winning_bid['discount_rate']
                
                # Update invoice with winner
                update_invoice_financing(invoice_id, 
                                        winning_investor_wallet=winning_investor,
                                        discount_rate=winning_discount,
                                        status="Awaiting Investor Funding")
                
                # === BIDDING AUTO-REFUND ===
                # Refund all losing bidders
                refund_details = []
                for bid in bids:
                    if bid['investor_wallet'] != winning_investor:
                        # Calculate refund amount: they bid (amount - discount)
                        bid_discount_amount = invoice_amount * (bid['discount_rate'] / 100)
                        bid_escrow_amount = invoice_amount - bid_discount_amount
                        
                        # Send refund to losing investor
                        refund_txid = send_asset(PLATFORM_WALLET, bid['investor_wallet'], ASSET_MAIN, bid_escrow_amount)
                        
                        if refund_txid:
                            refund_details.append({
                                "investor": bid['investor_wallet'],
                                "discount_rate": bid['discount_rate'],
                                "refund_amount": bid_escrow_amount,
                                "txid": refund_txid
                            })
                            
                            # Record refund on blockchain
                            refund_data = {
                                "wallet": session['wallet'],
                                "role": "platform",
                                "action": "bid_refund",
                                "invoice_id": invoice_id,
                                "investor_wallet": bid['investor_wallet'],
                                "refund_amount": bid_escrow_amount,
                                "discount_rate": bid['discount_rate'],
                                "reason": "Lost bid - refund escrow",
                                "refund_time": datetime.now(timezone.utc).isoformat(),
                                "refund_txid": refund_txid
                            }
                            publish_to_stream(STREAM_BIDS, f"refund_{invoice_id}_{bid['investor_wallet']}", refund_data)
                
                # Create winner announcement on blockchain
                winner_data = {
                    "wallet": session['wallet'],
                    "role": "platform",
                    "action": "bidding_ended",
                    "invoice_id": invoice_id,
                    "winning_bid": {
                        "investor_wallet": winning_investor,
                        "discount_rate": winning_discount,
                        "bid_time": winning_bid['bid_time']
                    },
                    "total_bids_received": len(bids),
                    "losing_bids_refunded": len(refund_details),
                    "refund_details": refund_details,
                    "winner_announcement_time": datetime.now(timezone.utc).isoformat()
                }
                
                txid = publish_to_stream(STREAM_BIDS, f"winner_{invoice_id}", winner_data)
                
                if txid:
                    log_activity_db(session['wallet'], "platform", 
                                   f"Bidding ended for invoice {invoice_id}: winner={winning_investor} at {winning_discount}%, refunded {len(refund_details)} losing bids",
                                   txid)
                    winners_count += 1
            else:
                # No bids received - mark as failed
                update_invoice_financing(invoice_id, status="No Bids Received")
    
    flash(f"✅ Bidding check complete: {winners_count} invoice(s) settled with refunds processed")
    return redirect(url_for('platform_dashboard'))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=True)