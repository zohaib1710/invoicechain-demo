# Invoice Financing Platform - API Endpoint Reference

## Authentication
All endpoints require Flask session with valid user role except `/login` and `/signup`

**Headers:** Flask session cookie (set automatically by login)
**Session Variables:** 
- `session['wallet']` - User's blockchain address
- `session['role']` - User role: 'seller', 'buyer', 'investor', 'platform'

---

## Invoice Management Endpoints

### POST /create_invoice
**Role:** seller
**Description:** Create new invoice for buyer to approve
**Form Parameters:**
- `buyer_wallet` (string) - Buyer's blockchain address
- `amount` (float) - Invoice amount in USD
- `details` (string) - Invoice description
- `payment_date` (string) - Expected payment date
- `period_days` (int) - Financing period in days

**Response:** Redirect to `/seller` with success flash message
**Blockchain:** Published to STREAM_INVOICES
**Database:** Added to invoices table with status='created'

---

## Buyer Endpoints

### POST /approve_invoice/{invoice_id}
**Role:** buyer
**Description:** Buyer approves invoice, deposits 1% security
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Auto-Calculated:** Security deposit = amount * 0.01
**Actions:**
1. Deduct 1% from buyer's USD balance
2. Transfer to PLATFORM_WALLET
3. Update invoice: status → "Financing Available"
4. Record in database: deposit_amount column

**Response:** Redirect to `/buyer` with flash message
**Blockchain:** Published to STREAM_FEES with action='deposit_received'
**Error Cases:**
- Invoice not found
- User not invoice buyer
- Insufficient USD balance

---

### POST /clear_invoice_payment/{invoice_id}
**Role:** buyer
**Description:** Final payment - buyer pays full invoice amount
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Prerequisites:** Invoice status must be "Funded"
**Actions:**
1. Transfer full invoice_amount from buyer → PLATFORM_WALLET
2. Update invoice: status → "Paid"

**Response:** Redirect to `/buyer`
**Blockchain:** Published to STREAM_PAYMENTS with action='clear_invoice_payment'
**Error Cases:**
- Invoice not "Funded"
- Insufficient USD balance
- Invoice not found

---

## Seller Endpoints

### POST /select_financing/{invoice_id}
**Role:** seller
**Description:** Select financing model and configure parameters
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Prerequisites:** Invoice status = "Financing Available", seller owns invoice

**Model 1: Fixed Investors**
**Form Parameters:**
- `financing_type` = 1
- `selected_investors` (list) - Investor wallets to select from
- `discount_rate` (float, 0-100) - Fixed discount percentage

**Database Updates:**
- financing_type = 1
- discount_rate = specified
- winning_investor_wallet = first from selected_investors list
- status = "Awaiting Investor Funding"

---

**Model 2: Selected Investors Bidding**
**Form Parameters:**
- `financing_type` = 2
- `selected_investors` (list) - Wallets allowed to bid
- `bidding_period_hours` (int, default=24) - Hours before auto-close

**Database Updates:**
- financing_type = 2
- bidding_period_end = now + (hours * 3600)
- status = "Open for Bidding"

---

**Model 3: Random Investors (Open Bidding)**
**Form Parameters:**
- `financing_type` = 3
- `bidding_period_hours` (int, default=48) - Hours for open bidding

**Database Updates:**
- financing_type = 3
- bidding_period_end = now + (hours * 3600)
- status = "Open for Bidding"

---

**Model 4: Retail Fractional**
**Form Parameters:**
- `financing_type` = 4
- `discount_rate` (float, 0-100) - Fixed discount for all fractional investors

**Database Updates:**
- financing_type = 4
- discount_rate = specified
- status = "Open for Fractional Investment"
- funded_amount = 0 (initially)

---

**All Models:**
**Response:** Redirect to `/seller`
**Blockchain:** Published to STREAM_INVOICES with full model configuration
**Error Cases:**
- Invoice not in "Financing Available" status
- User not seller
- Invoice not found
- Invalid financing_type

---

## Investor Endpoints

### POST /submit_bid/{invoice_id}
**Role:** investor
**Description:** Submit bid for Models 2 & 3 (bidding models)
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Form Parameters:**
- `discount_rate` (float, 0-100) - Proposed discount rate

**Prerequisites:** 
- Invoice status = "Open for Bidding"
- Current time < bidding_period_end
- financing_type = 2 or 3

**Actions:**
1. Validate discount_rate (0 < rate < 100)
2. Check bidding not expired
3. Store in bids table
4. Publish to blockchain

**Response:** Redirect to `/investor`
**Blockchain:** Published to STREAM_BIDS with action='submit_bid'
**Database:** Stored in bids table (invoice_id, investor_wallet, discount_rate, bid_time, txid)

**Error Cases:**
- Invoice not in "Open for Bidding" status
- Bidding period expired
- Invalid discount_rate
- Wrong financing_type

---

### POST /fund_invoice_fixed/{invoice_id}
**Role:** investor
**Description:** Fund invoice with fixed amount (Models 1, 2, 3)
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Prerequisites:** 
- Invoice status = "Awaiting Investor Funding"
- financing_type ∈ [1, 2, 3]
- Investor has sufficient USD balance

**Calculations:**
- funded_amount = invoice_amount * (1 - discount_rate/100)

**Actions:**
1. Transfer funded_amount from investor → seller
2. Update invoice:
   - winning_investor_wallet = investor
   - funded_amount = calculated
   - status = "Funded"

**Response:** Redirect to `/investor`
**Blockchain:** Published to STREAM_INVESTMENTS with full transaction details
**Database:** Updates invoices table, records on blockchain

**Error Cases:**
- Invoice not "Awaiting Investor Funding"
- Wrong financing_type
- Insufficient balance
- Invoice not found

---

### POST /fund_fraction/{invoice_id}
**Role:** investor
**Description:** Fund fractional amount (Model 4 only)
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Form Parameters:**
- `fractional_amount` (float) - Amount to invest

**Prerequisites:**
- Invoice status ∈ ["Open for Fractional Investment", "Funded"]
- financing_type = 4
- 0 < fractional_amount ≤ (invoice_amount - current_funded_amount)

**Actions:**
1. Validate amount against remaining balance
2. Transfer fractional_amount from investor → seller
3. Store in retail_investments table
4. Update invoice:
   - funded_amount += fractional_amount
   - Status auto-change to "Funded" if funded_amount >= invoice_amount

**Response:** Redirect to `/investor` with progress percentage
**Blockchain:** Published to STREAM_RETAIL with funding progress
**Database:** 
- Stored in retail_investments table
- Updates invoices.funded_amount

**Error Cases:**
- Wrong financing_type
- Amount exceeds remaining balance
- Insufficient USD balance
- Wrong invoice status

---

## Platform (Admin) Endpoints

### POST /check_bidding_ends
**Role:** platform (admin only)
**Description:** Check for expired bidding periods and select winners
**Path Parameters:** None

**Action:**
1. Find all invoices with status="Open for Bidding"
2. Check if current_time > bidding_period_end
3. For expired auctions:
   - Get all bids from bids table
   - Select winner (highest discount_rate bid)
   - Update winning invoice:
     - winning_investor_wallet = winner
     - discount_rate = winning_rate
     - status = "Awaiting Investor Funding"
4. Return count of winners selected

**Response:** Redirect to `/platform` with count flash message
**Blockchain:** Published to STREAM_BIDS for each winner
**Database:** Updates invoices table with winner details

**Error Cases:**
- No bids received (status → "No Bids Received")
- Multiple invoices can be processed simultaneously

---

### POST /process_settlement/{invoice_id}
**Role:** platform (admin only)
**Description:** Complete settlement: fees, payouts, refunds
**Path Parameters:**
- `invoice_id` (string) - Target invoice ID

**Prerequisites:** Invoice status = "Paid"

**Calculations:**
1. platform_fee = invoice_amount * 0.001 (0.1%)
2. net_amount = invoice_amount - platform_fee

**For Models 1, 2, 3 (Single Investor):**
- winner_wallet = winning_investor_wallet from invoice
- investor_payout = net_amount * (1 - discount_rate/100)

**For Model 4 (Retail Multiple):**
- For each row in retail_investments table:
  - proportion = fractional_amount / total_funded
  - investor_payout = net_amount * proportion * (1 - discount_rate/100)

**For All Models:**
- buyer_refund = invoice.deposit_amount (1% security refund)

**Actions:**
1. Calculate and publish platform fee to STREAM_FEES
2. Send investor payout(s) from PLATFORM_WALLET
3. Send buyer security deposit refund from PLATFORM_WALLET
4. Update invoice: status = "Completed"
5. Publish settlement summary to STREAM_PAYMENTS

**Response:** Redirect to `/platform` with summary flash message
**Blockchain:** 
- Records to STREAM_FEES (platform fee)
- Records to STREAM_INVESTMENTS/STREAM_RETAIL (investor payouts)
- Records to STREAM_REPAYMENTS (security deposit refund)
- Records to STREAM_PAYMENTS (settlement complete)
**Database:** Updates invoice status to "Completed"

**Error Cases:**
- Invoice not in "Paid" status
- Wrong financing_type
- No investor wallet found
- Insufficient PLATFORM_WALLET balance

---

## Deposit Management Endpoints

### POST /request_deposit
**Role:** buyer, investor
**Description:** Request USD deposit to account
**Form Parameters:**
- `amount` (float) - Deposit amount requested
- `purpose` (string) - Purpose of deposit

**Response:** Redirect to user dashboard
**Blockchain:** Published to STREAM_DEPOSITS
**Database:** Added to deposit_requests table with status='pending'

---

### POST /approve_deposit/{deposit_id}
**Role:** platform (admin only)
**Description:** Approve deposit request
**Path Parameters:**
- `deposit_id` (int) - Database deposit ID

**Actions:**
1. Transfer requested amount from PLATFORM_WALLET to requester
2. Update deposit_requests: status = "approved"

**Response:** Redirect to `/platform`
**Blockchain:** Published to STREAM_DEPOSITS with action='approve_deposit'

---

### POST /reject_deposit/{deposit_id}
**Role:** platform (admin only)
**Description:** Reject deposit request
**Path Parameters:**
- `deposit_id` (int) - Database deposit ID

**Actions:**
1. Update deposit_requests: status = "rejected"
2. No USD transferred

**Response:** Redirect to `/platform`
**Blockchain:** Published to STREAM_DEPOSITS with action='reject_deposit'

---

## Authentication Endpoints

### GET/POST /login
**Role:** any
**Description:** User login
**Form Parameters:**
- `name` (string) - Username
- `password` (string) - Password

**Session Set:**
- session['wallet'] = user's blockchain address
- session['role'] = user's role

**Response:** Redirect to role-appropriate dashboard

---

### GET/POST /signup
**Role:** any
**Description:** New user registration
**Form Parameters:**
- `name` (string) - Username (can be duplicate)
- `role` (string) - 'seller', 'buyer', or 'investor'
- `password` (string) - Password

**Actions:**
1. Create blockchain wallet (getnewaddress)
2. Grant role-specific stream permissions
3. Add user to database
4. Record on STREAM_ACTIVITY

**Response:** Redirect to `/login`

---

### GET /logout
**Role:** any
**Description:** User logout
**Response:** Redirect to `/login`, clear session

---

## Dashboard Endpoints

### GET /seller
**Role:** seller
**Description:** Seller dashboard - view invoices
**Data:** Invoices owned by seller, wallet balance
**Response:** seller_dashboard.html

---

### GET /buyer
**Role:** buyer
**Description:** Buyer dashboard - view and approve invoices
**Data:** Invoices sent to buyer, pending approvals, balance
**Response:** buyer_dashboard.html

---

### GET /investor
**Role:** investor
**Description:** Investor dashboard - view opportunities, bids, investments
**Data:** Available invoices, my deposits, my investments, balance
**Response:** investor_dahboard.html

---

### GET /platform
**Role:** platform
**Description:** Admin platform dashboard
**Data:** All invoices, all activities, deposit requests, total fees
**Response:** platform_dashboard.html

---

## HTTP Status Codes

| Code | Meaning |
|------|---------|
| 302 | Redirect (successful action) |
| 200 | GET request success |
| 401 | Unauthorized (not logged in) |
| 403 | Forbidden (wrong role) |
| 404 | Invoice/deposit not found |

---

## Error Handling

All endpoints return flash messages for errors:
```python
flash("❌ Error message") # Red flash
flash("✅ Success message") # Green flash
```

Common error patterns:
- Invoice not found → 404 redirect
- Wrong status → Redirect with error flash
- Wrong role → 403 redirect via @role_required decorator
- Not logged in → 401 redirect via @login_required decorator

---

## Database Table References

### invoices
```
id, invoice_id, seller_wallet, buyer_wallet, amount, details, 
period, payment_date, status, created_ts, txid, deposit_amount,
financing_type, discount_rate, bidding_period_end, 
winning_investor_wallet, funded_amount
```

### bids
```
id, invoice_id, investor_wallet, discount_rate, bid_time, txid
```

### retail_investments
```
id, invoice_id, investor_wallet, fractional_amount, 
discount_rate, investment_time, txid
```

### users
```
id, name, role, password, wallet, created_ts
```

### deposit_requests
```
id, wallet, amount, purpose, status, created_ts, txid, deposit_id
```

---

## Blockchain Stream Keys

All records published with format:
```json
{
  "key": "{action}_{invoice_id}[_{wallet}]",
  "data": {
    "wallet": "...",
    "role": "...",
    "action": "...",
    [model-specific fields],
    "timestamp": "ISO8601"
  }
}
```

Key format enables easy blockchain querying and audit trails.

---

## Rate Limiting
Currently no rate limiting - recommend adding for production

## CORS
Currently disabled - add for cross-origin if needed

## Deployment Notes
- All USD amounts treated as floats (2 decimal precision recommended)
- Blockchain addresses validated as Multichain format
- No external API dependencies (uses direct JSON-RPC)
- SQLite database (consider PostgreSQL for production)
