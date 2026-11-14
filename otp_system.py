#!/usr/bin/env python3
"""
OTP System - Standalone module for TRON authentication.
Stores OTPs in otp_store.json for cross-checking by the Streamlit app.
"""

import json
import os
import secrets
import smtplib
import email.message
from datetime import datetime, timedelta, timezone

# Configuration
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EMAIL_CONFIG_FILE = os.path.join(BASE_DIR, "email.json")
OTP_STORE_FILE = os.path.join(BASE_DIR, "otp_store.json")


def load_email_config():
    """Load email configuration from email.json."""
    if os.path.exists(EMAIL_CONFIG_FILE):
        with open(EMAIL_CONFIG_FILE, 'r') as f:
            return json.load(f)
    return None


def load_otp_store():
    """Load OTP store from otp_store.json."""
    if os.path.exists(OTP_STORE_FILE):
        with open(OTP_STORE_FILE, 'r') as f:
            return json.load(f)
    return {}


def save_otp_store(store):
    """Save OTP store to otp_store.json."""
    with open(OTP_STORE_FILE, 'w') as f:
        json.dump(store, f, indent=2)


def cleanup_expired(store):
    """Remove expired OTPs."""
    now = datetime.now(timezone.utc)
    cleaned = {}
    for email, record in store.items():
        expires_at = datetime.fromisoformat(record.get("expires_at", ""))
        if now <= expires_at:
            cleaned[email] = record
    return cleaned


def generate_and_send_otp(recipient_email):
    """Generate OTP, email it, and store in otp_store.json for 5 minutes."""
    config = load_email_config()
    if not config:
        return {"success": False, "error": "email.json not found"}

    recipient_email = recipient_email.lower().strip()
    allowed = set(e.lower().strip() for e in config.get("allowed_emails", []))

    # Empty whitelist = allow all (username lookup already validated ownership)
    if allowed and recipient_email not in allowed:
        return {"success": False, "error": "Email not authorized"}

    # Generate OTP
    otp = f"{secrets.randbelow(1000000):06d}"
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    # Store in file
    store = load_otp_store()
    store = cleanup_expired(store)
    store[recipient_email] = {
        "otp": otp,
        "expires_at": expires_at.isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    save_otp_store(store)

    # Send email
    msg = email.message.EmailMessage()
    msg["Subject"] = "TRON Access - One-Time Password"
    msg["From"] = config.get("sender_email", "")
    msg["To"] = recipient_email
    msg.set_content(
        f"Your TRON OTP code is: {otp}\n\n"
        f"This code will expire in 5 minutes."
    )

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(
                config.get("sender_email", ""),
                config.get("sender_app_password", "")
            )
            server.send_message(msg)
        return {"success": True, "message": f"OTP sent to {recipient_email}"}
    except Exception as e:
        return {"success": False, "error": f"SMTP error: {e}"}


def verify_otp(recipient_email, input_otp):
    """Verify OTP against otp_store.json."""
    recipient_email = recipient_email.lower().strip()
    store = load_otp_store()
    store = cleanup_expired(store)
    save_otp_store(store)  # Save cleaned store

    record = store.get(recipient_email)
    if not record:
        return {"success": False, "error": "No OTP requested for this email"}

    if secrets.compare_digest(record["otp"], input_otp.strip()):
        # Burn OTP after successful use
        del store[recipient_email]
        save_otp_store(store)
        return {"success": True, "message": "OTP verified"}

    return {"success": False, "error": "Incorrect OTP"}


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python otp_system.py send <email>")
        print("  python otp_system.py verify <email> <otp>")
        sys.exit(0)

    action = sys.argv[1]
    if action == "send":
        email = sys.argv[2]
        result = generate_and_send_otp(email)
        print(json.dumps(result, indent=2))
    elif action == "verify":
        email = sys.argv[2]
        otp = sys.argv[3]
        result = verify_otp(email, otp)
        print(json.dumps(result, indent=2))
