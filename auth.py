#!/usr/bin/env python3
"""
TRON Auth - Onboarding state machine + trusted user store.
No Telegram, no Streamlit — pure logic so it can be tested standalone.

States per chat_id:
  None / missing        -> needs username
  {"state": "await_username"}
  {"state": "await_email_confirm", "username":..., "email":...}
  {"state": "await_otp", "username":..., "email":...}
  {"state": "ready"}
"""

import json
import os
import re
from datetime import datetime, timezone

from minitron_lookup import get_details
from otp_system import generate_and_send_otp, verify_otp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TRUSTED_FILE = os.path.join(BASE_DIR, "trusted_users.json")

# ---------------------------------------------------------------------------
# Bypass (skip OTP). Set TRON_BYPASS_PASSWORD env var to override.
# ---------------------------------------------------------------------------
BYPASS_PASSWORD = os.environ.get("TRON_BYPASS_PASSWORD", "your_by_pass_password")
BYPASS_LOG = os.path.join(BASE_DIR, "bypass_audit.log")
BYPASS_TTL_MINUTES = 15      # bypass trust auto-expires after this


def _log_bypass(chat_id, username):
    """Audit trail — every bypass use is logged."""
    try:
        with open(BYPASS_LOG, "a") as f:
            ts = datetime.now(timezone.utc).isoformat()
            f.write(f"{ts}\tchat_id={chat_id}\tusername={username}\n")
    except Exception:
        pass

# In-memory session state: {chat_id (str): {...}}
SESSIONS = {}


# ---------------------------------------------------------------------------
# Trusted store
# ---------------------------------------------------------------------------
def load_trusted():
    if os.path.exists(TRUSTED_FILE):
        try:
            with open(TRUSTED_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_trusted(store):
    with open(TRUSTED_FILE, "w") as f:
        json.dump(store, f, indent=2)


def is_backend_available():
    """Instant check to see if the API is reachable (1 second timeout)."""
    import socket
    from urllib.parse import urlparse
    from minitron_client import get_api_url
    
    try:
        parsed = urlparse(get_api_url())
        host = parsed.hostname
        port = parsed.port or 80
        
        # Open a socket with 1s timeout — instant fail if backend is down
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except Exception:
        return False

def refresh_trust(chat_id):
    """
    If the user is on a temporary session (bypass), reset their expiry timer
    to now + BYPASS_TTL_MINUTES.
    """
    from datetime import timedelta
    store = load_trusted()
    key = str(chat_id)
    rec = store.get(key)
    if rec and rec.get("expires_at"):
        now = datetime.now(timezone.utc)
        rec["expires_at"] = (now + timedelta(minutes=BYPASS_TTL_MINUTES)).isoformat()
        save_trusted(store)
        return True
    return False


def get_trusted(chat_id):
    """
    Return the trusted record for this chat_id, or None.
    Auto-expires records whose expires_at has passed.
    """
    store = load_trusted()
    key = str(chat_id)
    rec = store.get(key)
    if not rec:
        return None
    exp = rec.get("expires_at")
    if exp:
        try:
            exp_str = str(exp).replace('Z', '+00:00')
            exp_dt = datetime.fromisoformat(exp_str.replace('Z', '+00:00'))
            if datetime.now(timezone.utc) >= exp_dt:
                # Expired — wipe it
                del store[key]
                save_trusted(store)
                SESSIONS.pop(key, None)
                return None
        except Exception:
            # Malformed expires_at → treat as expired for safety
            del store[key]
            save_trusted(store)
            return None
    return rec


def trust_user(chat_id, username, full_name=None, email=None, ttl_minutes=None):
    """
    Persist chat_id -> username binding.
    ttl_minutes=None → permanent (OTP path)
    ttl_minutes=N    → expires after N minutes (bypass path)
    """
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(minutes=ttl_minutes)).isoformat() if ttl_minutes else None
    store = load_trusted()
    store[str(chat_id)] = {
        "username": username,
        "full_name": full_name,
        "email": email,
        "verified_at": now.isoformat(),
        "expires_at": expires_at,
    }
    save_trusted(store)


def revoke_user(chat_id):
    store = load_trusted()
    store.pop(str(chat_id), None)
    save_trusted(store)
    SESSIONS.pop(str(chat_id), None)


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------
def get_session(chat_id):
    return SESSIONS.get(str(chat_id), {})


def set_session(chat_id, **kw):
    s = SESSIONS.get(str(chat_id), {})
    s.update(kw)
    SESSIONS[str(chat_id)] = s
    return s


def clear_session(chat_id):
    SESSIONS.pop(str(chat_id), None)


# ---------------------------------------------------------------------------
# Email masking
# ---------------------------------------------------------------------------
def mask_email(email):
    """macisuman@gmail.com -> mac***@gmail.com"""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 3:
        return f"{local[0]}***@{domain}"
    return f"{local[:3]}***@{domain}"


# ---------------------------------------------------------------------------
# Onboarding entry points
# ---------------------------------------------------------------------------
def start(chat_id):
    """
    Called on /start. Returns dict describing what the bot should do:
      {"action": "ready", "record": {...}}       -> already trusted
      {"action": "ask_username"}                 -> needs onboarding
    """
    rec = get_trusted(chat_id)
    if rec:
        set_session(chat_id, state="ready")
        return {"action": "ready", "record": rec}
    set_session(chat_id, state="await_username")
    return {"action": "ask_username"}


def handle_username(chat_id, username):
    """
    User typed a username.
    Returns:
      {"action": "ask_confirm", "masked": "...", "username": "..."}
      {"action": "error", "message": "..."}
    """
    raw = username.strip()
    if not raw:
        return {"action": "error", "message": "Please enter a username."}

    # ── BYPASS PATH ─────────────────────────────────────────────
    # If the user typed the magic string, switch session to bypass mode
    # and ask for the real username. No OTP will be required.
    if raw == BYPASS_PASSWORD:
        set_session(chat_id, state="await_bypass_username")
        return {"action": "ask_bypass_username"}

    # ── NORMAL PATH ─────────────────────────────────────────────
    username = raw

    if "@" in username:
        return {"action": "error",
                "message": "Please enter your username (e.g. john_doe), not your email."}

    try:
        details = get_details(username)
    except Exception as e:
        return {"action": "error", "message": f"Lookup failed: {e}"}

    if not details or not details.get("success"):
        err = (details or {}).get("error", "no response")
        return {"action": "error", "message": f"Username not found ({err}). Try again."}

    results = details.get("results") or []
    if not results:
        return {"action": "error", "message": "No account found with that username."}

    match = results[0]
    email = match.get("email", "").strip()
    if not email or "@" not in email:
        return {"action": "error",
                "message": "This account has no email on file. Contact support."}

    set_session(chat_id,
                state="await_email_confirm",
                username=username,
                email=email,
                full_name=match.get("full_name"),
                service_plan=match.get("service_plan"),
                expiry_date=match.get("expiry_date"),
                address=match.get("address"))

    return {
        "action": "ask_confirm",
        "username": username,
        "full_name": match.get("full_name", "N/A"),
        "masked": mask_email(email),
    }


def handle_bypass_username(chat_id, username):
    """
    User is in bypass mode (already entered the magic string).
    Look up the username in Diameter, trust immediately, no OTP.
    Returns:
      {"action": "trusted", "record": {...}}
      {"action": "error", "message": "..."}
    """
    s = get_session(chat_id)
    if s.get("state") != "await_bypass_username":
        return {"action": "error", "message": "Bypass not active. Send /start."}

    username = username.strip()
    if not username:
        return {"action": "error", "message": "Please enter a username."}
    if "@" in username:
        return {"action": "error",
                "message": "Please enter your username (e.g. john_doe), not your email."}

    try:
        details = get_details(username)
    except Exception as e:
        return {"action": "error", "message": f"Lookup failed: {e}"}

    if not details or not details.get("success"):
        err = (details or {}).get("error", "no response")
        return {"action": "error", "message": f"Username not found ({err}). Try again."}

    results = details.get("results") or []
    if not results:
        return {"action": "error", "message": "No account found with that username."}

    match = results[0]
    full_name = match.get("full_name")
    email = match.get("email")

    trust_user(chat_id, username, full_name=full_name, email=email,
               ttl_minutes=BYPASS_TTL_MINUTES)
    set_session(chat_id, state="ready")
    _log_bypass(chat_id, username)

    return {"action": "trusted", "record": get_trusted(chat_id)}


def handle_confirm(chat_id, yes):
    """
    User answered Yes/No to the masked email.
    Returns:
      {"action": "otp_sent", "masked": "..."}    -> OTP emailed
      {"action": "ask_username"}                 -> user said No, restart
      {"action": "error", "message": "..."}
    """
    s = get_session(chat_id)
    if s.get("state") != "await_email_confirm":
        return {"action": "error", "message": "Nothing to confirm."}

    if not yes:
        set_session(chat_id, state="await_username",
                    username=None, email=None)
        return {"action": "ask_username"}

    email = s.get("email")
    if not email:
        return {"action": "error", "message": "Email missing from session."}

    result = generate_and_send_otp(email)
    if not result.get("success"):
        return {"action": "error",
                "message": f"Failed to send OTP: {result.get('error', 'unknown')}"}

    set_session(chat_id, state="await_otp")
    return {"action": "otp_sent", "masked": mask_email(email)}


def handle_otp(chat_id, code):
    """
    User typed the OTP.
    Returns:
      {"action": "trusted", "record": {...}}    -> done, now trusted
      {"action": "error", "message": "..."}     -> wrong code (stay in await_otp)
    """
    s = get_session(chat_id)
    if s.get("state") != "await_otp":
        return {"action": "error", "message": "No OTP pending. Send /start."}

    email = s.get("email")
    username = s.get("username")
    if not email or not username:
        return {"action": "error", "message": "Session lost. Send /start."}

    result = verify_otp(email, code.strip())
    if not result.get("success"):
        return {"action": "error",
                "message": f"{result.get('error', 'Incorrect code')}. Try again."}

    trust_user(chat_id, username,
               full_name=s.get("full_name"),
               email=email)
    set_session(chat_id, state="ready")
    rec = get_trusted(chat_id)
    return {"action": "trusted", "record": rec}


# ---------------------------------------------------------------------------
# CLI self-test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    print("Auth self-test. Commands:")
    print("  start <chat_id>")
    print("  user  <chat_id> <username>")
    print("  yes   <chat_id>")
    print("  no    <chat_id>")
    print("  otp   <chat_id> <code>")
    print("  who   <chat_id>")
    print("  revoke <chat_id>")
    print("  quit")
    print()
    while True:
        try:
            line = input("auth> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        parts = line.split()
        cmd = parts[0].lower()
        try:
            if cmd == "quit":
                break
            elif cmd == "start":
                print(start(parts[1]))
            elif cmd == "user":
                r = handle_username(parts[1], parts[2])
                print(r)
                # If bypass was triggered, prompt for the real username
                if isinstance(r, dict) and r.get("action") == "ask_bypass_username":
                    real = input("bypass> username: ").strip()
                    print(handle_bypass_username(parts[1], real))
            elif cmd == "yes":
                print(handle_confirm(parts[1], True))
            elif cmd == "no":
                print(handle_confirm(parts[1], False))
            elif cmd == "otp":
                print(handle_otp(parts[1], parts[2]))
            elif cmd == "who":
                print(get_trusted(parts[1]))
            elif cmd == "revoke":
                revoke_user(parts[1])
                print("revoked")
            else:
                print("unknown command")
        except Exception as e:
            print(f"error: {e}")
