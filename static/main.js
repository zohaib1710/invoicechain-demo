const API_URL = "http://127.0.0.1:5001";

// Wallet lookup for form fields
async function lookupWallet(inputId, displayId) {
    const wallet = document.getElementById(inputId)?.value;
    const displayElement = document.getElementById(displayId);
    
    if (!wallet) {
        if (displayElement) displayElement.textContent = "";
        return;
    }
    
    try {
        const response = await fetch(`/api/lookup_wallet/${wallet}`);
        const data = await response.json();
        if (displayElement) {
            displayElement.textContent = data.username ? `(${data.username})` : "(Unknown)";
            displayElement.style.color = data.username ? "green" : "red";
        }
    } catch (error) {
        if (displayElement) {
            displayElement.textContent = "(Lookup failed)";
            displayElement.style.color = "red";
        }
    }
}

// Add input event listeners for wallet fields
document.addEventListener("DOMContentLoaded", function() {
    // Find all wallet input fields and attach lookup
    const walletInputs = document.querySelectorAll("[data-wallet-lookup]");
    walletInputs.forEach(input => {
        const displayId = input.getAttribute("data-wallet-lookup");
        input.addEventListener("input", () => lookupWallet(input.id, displayId));
    });
});

async function createWallet() {
    const role = document.getElementById("wallet_role").value;
    const res = await fetch(`${API_URL}/create_wallet`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role })
    });
    const data = await res.json();
    document.getElementById("wallet_result").textContent = JSON.stringify(data, null, 2);
}

async function createInvoice() {
    const data = {
        seller_role: document.getElementById("seller_role").value,
        buyer_role: document.getElementById("buyer_role").value,
        amount: Number(document.getElementById("amount").value),
        details: document.getElementById("details").value,
        payment_date: document.getElementById("payment_date").value,
        period_days: Number(document.getElementById("period_days").value)
    };
    const res = await fetch(`${API_URL}/create_invoice`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data)
    });
    const result = await res.json();
    document.getElementById("invoice_result").textContent = JSON.stringify(result, null, 2);
}

async function approveInvoice() {
    const data = {
        invoice_id: document.getElementById("invoice_id").value,
        buyer_role: document.getElementById("buyer_role_approve").value,
        security_deposit: Number(document.getElementById("security_deposit").value)
    };
    const res = await fetch(`${API_URL}/approve_invoice`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data)
    });
    const result = await res.json();
    document.getElementById("approve_result").textContent = JSON.stringify(result, null, 2);
}

async function getInvoices() {
    const res = await fetch(`${API_URL}/invoices`);
    const data = await res.json();
    document.getElementById("all_invoices").textContent = JSON.stringify(data, null, 2);
}