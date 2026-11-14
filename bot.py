#!/usr/bin/env python3
"""
TRON Telegram Bot — AI-Powered Fiber ISP Support
"""

import os
import asyncio
import logging
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

import auth
import tron_agent
import minitron_client

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(BASE_DIR, "bot_token.txt")
LOG_FILE = os.path.join(BASE_DIR, "bot.log")

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
log = logging.getLogger("tron-bot")

# In-memory caches
HISTORY = {}
PROFILES = {}  # {chat_id: {"username": str, "report": str, "connection_up": bool, "plan_speed": int}}

def get_profile(username):
    """Fetch and cache the user profile from the backend."""
    try:
        raw = minitron_client.search_username(username)
        if not raw:
            return {"report": "Report unavailable.", "connection_up": False, "plan_speed": 0}
        
        report = minitron_client.generate_initial_report(raw)
        
        # Connection detection logic
        t = report.lower()
        is_up = "🟢 online" in t or "🟢 reachable" in t
        if "🔴 offline" in t or "🔴 unreachable" in t or "loss of signal" in t or "los" in t:
            is_up = False
            
        # Plan speed logic
        import re as regex
        plan_speed = 0
        match = regex.search(r"Plan:\s+(.+)", report)
        if match:
            plan_name = match.group(1).strip()
            speeds = {
                "FiberMax Home": 50, "FiberMax LitePlus": 20, 
                "FiberMax Home Extra": 75, "FiberMax Ultra": 100, 
                "FiberMax Ultimate+": 220, "FiberMax Ultimate": 145, 
                "AirFiber Home": 50, "FibreHome-OutsideLagos": 50
            }
            plan_speed = speeds.get(plan_name, 0)
            
        return {"report": report, "connection_up": is_up, "plan_speed": plan_speed}
    except Exception as e:
        return {"report": f"Error: {e}", "connection_up": False, "plan_speed": 0}

def load_token():
    if not os.path.exists(TOKEN_FILE):
        raise SystemExit(f"Missing {TOKEN_FILE} — paste your BotFather token there.")
    with open(TOKEN_FILE) as f:
        tok = f.read().strip()
    if not tok or tok == "PASTE_YOUR_TOKEN_HERE":
        raise SystemExit("bot_token.txt still has the placeholder.")
    return tok

async def send(update: Update, text: str, **kw):
    """Reply to whichever update object we got (message or callback)."""
    if update.callback_query:
        await update.callback_query.message.reply_text(text, **kw)
    else:
        await update.message.reply_text(text, **kw)

def confirm_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Yes, send OTP", callback_data="confirm_yes"),
            InlineKeyboardButton("❌ No, retry", callback_data="confirm_no"),
        ]
    ])

# ---------------------------------------------------------------------------
# /start
# ---------------------------------------------------------------------------
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    
    try:
        rec = auth.get_trusted(chat_id)
        if rec:
            auth.set_session(chat_id, state="ready")
            name = rec.get("full_name") or rec["username"]
            msg = (
                "⚡ TRON\n" +
                "An AI solution for ISPs\n\n" +
                f"Welcome back, {name} 👋\n" +
                "I'm ready — ask me anything about your connection."
            )
            await send(update, msg)
            return
    except Exception:
        pass

    try:
        auth.set_session(chat_id, state="await_username")
    except Exception:
        pass

    intro = (
        "⚡ <b>TRON</b>\n" +
        "<i>An AI solution for ISPs</i>\n\n" +
        "Hello! I am TRON, an AI assistant for Fiber ISPs subscribers.\n\n" +
        "I can help with a variety of tasks, including:\n\n" +
        "1. Checking your connection status and account information.\n" +
        "2. Assisting with WiFi settings like changing your SSID or password.\n" +
        "3. Providing options for plan upgrades or downgrades.\n" +
        "4. Listing connected devices.\n" +
        "5. Checking your current upload and download speeds.\n" +
        "6. Raising a support ticket if you need to speak to a human representative.\n\n" +
        "👨‍💻 <b>Need a human?</b> Contact support on WhatsApp:\n" +
        "https://wa.me/2348096096220\n\n" +
        "👉 <b>Please enter your ISP username to begin and if you don't know it kindly reach out to the support team:</b>\n" +
        "<i>(example: john_doe)</i>"
    )
    
    await send(update, intro, parse_mode="HTML")

# ---------------------------------------------------------------------------
# /help
# ---------------------------------------------------------------------------
async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await send(
        update,
        "🤖 <b>TRON Help</b>\n\n" +
        "• /start - Begin or restart\n" +
        "• /whoami - Show my account\n" +
        "• /logout - Sign out\n" +
        "• /help - Show this menu\n\n" +
        "Once verified, just type your question to chat with TRON.",
        parse_mode="HTML",
    )

# ---------------------------------------------------------------------------
# /logout
# ---------------------------------------------------------------------------
async def cmd_logout(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    auth.revoke_user(chat_id)
    HISTORY.pop(chat_id, None)
    PROFILES.pop(chat_id, None)
    await send(update, "🔒 Logged out. Send /start to authenticate again.")

# ---------------------------------------------------------------------------
# /whoami
# ---------------------------------------------------------------------------
async def cmd_whoami(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    rec = auth.get_trusted(chat_id)
    if not rec:
        await send(update, "You are not authenticated. Send /start.")
        return
    await send(
        update,
        f"👤 Username: <code>{rec['username']}</code>\n" +
        f"📛 Name: {rec.get('full_name') or 'N/A'}\n" +
        f"📧 Email: {rec.get('email') or 'N/A'}\n" +
        f"✅ Verified: {rec.get('verified_at')}",
        parse_mode="HTML",
    )

# ---------------------------------------------------------------------------
# Callback: Yes/No on the email confirmation
# ---------------------------------------------------------------------------
async def on_confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    choice = query.data

    result = auth.handle_confirm(chat_id, yes=(choice == "confirm_yes"))

    if result["action"] == "otp_sent":
        await query.edit_message_text(
            f"📧 OTP sent to <b>{result['masked']}</b>.\nEnter the 6-digit code:",
            parse_mode="HTML",
        )
    elif result["action"] == "ask_username":
        await query.edit_message_text("Okay. Enter your username again:")
    elif result["action"] == "error":
        await query.edit_message_text(f"⚠️ {result['message']}")
    else:
        await query.edit_message_text(f"⚠️ Unexpected: {result}")

# ---------------------------------------------------------------------------
# The TRON agent bridge
# ---------------------------------------------------------------------------
async def handle_tron_chat(update: Update, rec_username: str):
    chat_id = update.effective_chat.id
    user_text = (update.message.text or "").strip()
    if not user_text:
        return

    await update.message.chat.send_action("typing")

    profile = PROFILES.get(chat_id)
    if profile:
        cached = profile["report"]
    else:
        cached = HISTORY.get(chat_id, {}).get("report")
        if not cached:
            try:
                raw = minitron_client.search_username(rec_username)
                cached = minitron_client.generate_initial_report(raw) if raw else "No report available."
            except Exception as e:
                cached = f"Report fetch failed: {e}"
            HISTORY.setdefault(chat_id, {})["report"] = cached

    history = HISTORY.get(chat_id, {}).get("messages", [])

    try:
        result = await asyncio.to_thread(
            tron_agent.chat,
            username=rec_username,
            initial_report=cached,
            history=history,
            user_message=user_text,
        )
    except Exception as e:
        log.exception("tron_agent error")
        await send(update, f"⚠️ TRON error: {e}")
        return

    HISTORY.setdefault(chat_id, {})["messages"] = result["new_history"]
    await send(update, result["reply"])

# ---------------------------------------------------------------------------
# Unknown command fallback
# ---------------------------------------------------------------------------
async def on_unknown_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    rec = auth.get_trusted(chat_id)
    if not rec:
        await send(update, "You are not authenticated. Please send /start.")
    else:
        await send(update, "Unknown command. Type your question directly to TRON.")

# ---------------------------------------------------------------------------
# Plain text — routed by session state
# ---------------------------------------------------------------------------
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = (update.message.text or "").strip()
    if not text:
        return

    rec = auth.get_trusted(chat_id)
    sess = auth.get_session(chat_id)
    state = sess.get("state")

    if rec:
        try:
            auth.refresh_trust(chat_id)
        except Exception:
            pass

    if rec and state in (None, "ready"):
        await handle_tron_chat(update, rec["username"])
        return

    if not rec:
        if state is None or state == "await_username":
            if state == "await_username" and text.lower() in ("hi", "hello", "hey", "help"):
                await send(update, "👉 Please enter your <b>ISP username</b> to continue.\n<i>(example: john_doe)</i>", parse_mode="HTML")
                return
            elif state is None:
                await cmd_start(update, ctx)
                return

    if state == "await_username":
        if text.lower() in ("hi", "hello", "hey", "start", "help"):
            await send(update, "👉 Please enter your <b>ISP username</b> to continue.\n<i>(example: john_doe)</i>", parse_mode="HTML")
            return

        result = auth.handle_username(chat_id, text)
        if result["action"] == "ask_bypass_username":
            await send(update, "🔑 <b>Bypass accepted.</b>\n\n👉 Enter the <b>username</b> to impersonate:", parse_mode="HTML")
        elif result["action"] == "ask_confirm":
            await send(
                update,
                f"👤 Username: <code>{result['username']}</code>\n" +
                f"📛 Name: {result['full_name']}\n" +
                f"📧 Email: <b>{result['masked']}</b>\n\n" +
                "Is this email correct?",
                parse_mode="HTML",
                reply_markup=confirm_keyboard(),
            )
        elif result["action"] == "error":
            await send(update, f"⚠️ {result['message']}\n\n👉 Try another username:", parse_mode="HTML")
        return

    if state == "await_bypass_username":
        result = auth.handle_bypass_username(chat_id, text)
        if result["action"] == "trusted":
            r = result["record"]
            await send(update, "⏳ Hold on, currently getting your details...")
            prof = await asyncio.to_thread(get_profile, r["username"])
            PROFILES[chat_id] = {"username": r["username"], **prof}
            
            status_icon = "🟢 ONLINE" if prof["connection_up"] else "🔴 OFFLINE"
            await send(
                update,
                f"✅ <b>Bypass login complete.</b>\n" +
                f"Username: <code>{r['username']}</code>\n" +
                f"Name: {r.get('full_name') or 'N/A'}\n" +
                f"📶 Status: {status_icon}\n\n" +
                "TRON is ready.",
                parse_mode="HTML",
            )
        elif result["action"] == "error":
            await send(update, f"⚠️ {result['message']}")
        return

    if state == "await_email_confirm":
        await send(update, "Please tap ✅ or ❌ above.")
        return

    if state == "await_otp":
        result = auth.handle_otp(chat_id, text)
        if result["action"] == "trusted":
            r = result["record"]
            await send(update, "⏳ Hold on, currently getting your details...")
            prof = await asyncio.to_thread(get_profile, r["username"])
            PROFILES[chat_id] = {"username": r["username"], **prof}
            
            status_icon = "🟢 ONLINE" if prof["connection_up"] else "🔴 OFFLINE"
            await send(
                update,
                f"✅ <b>Verified!</b> Welcome, {r.get('full_name') or r['username']}.\n" +
                f"📶 Status: {status_icon}\n\n" +
                "TRON is ready.",
                parse_mode="HTML",
            )
        elif result["action"] == "error":
            await send(update, f"⚠️ {result['message']}")
        return

    HISTORY.pop(chat_id, None)
    await send(update, "🔒 Your session expired or you're not authenticated.\nSend /start to authenticate.")

# ---------------------------------------------------------------------------
# Error handler
# ---------------------------------------------------------------------------
async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    import traceback
    err = ctx.error
    print("\n🚨 BOT CRASHED! Here is the traceback:\n")
    traceback.print_exception(type(err), err, err.__traceback__)
    print("\n")
    log.exception("Unhandled error", exc_info=err)
    
    if isinstance(update, Update) and update.effective_chat:
        try:
            await ctx.bot.send_message(
                update.effective_chat.id,
                "⚠️ System error. Please send /start to try again.",
            )
        except Exception:
            pass

# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    token = load_token()
    app = (
        Application.builder()
        .token(token)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .get_updates_connect_timeout(30.0)
        .get_updates_read_timeout(30.0)
        .build()
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("logout", cmd_logout))
    app.add_handler(CommandHandler("whoami", cmd_whoami))
    app.add_handler(CallbackQueryHandler(on_confirm, pattern=r"^confirm_(yes|no)$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.COMMAND, on_unknown_command))
    app.add_error_handler(on_error)

    log.info("TRON bot starting")
    print("🤖 TRON bot running. Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
