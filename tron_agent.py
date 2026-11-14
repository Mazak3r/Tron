#!/usr/bin/env python3
"""
TRON Agent — OpenAI chat with tool calling.
Stateless functions: caller supplies chat_id, username, message history.
The Telegram layer owns conversation memory.
"""

import os
import json
import logging
from openai import OpenAI

import minitron_client
from minitron_lookup import (
    onu_scan,
    onu_wifi,
    onu_change_wifi,
    get_traffic,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE_DIR, "openai_key.txt")
LOG_FILE = os.path.join(BASE_DIR, "tron_agent.log")

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
log = logging.getLogger("tron-agent")


def _load_key():
    if not os.path.exists(KEY_FILE):
        raise SystemExit(f"Missing {KEY_FILE} — paste your OpenAI key there.")
    with open(KEY_FILE) as f:
        key = f.read().strip()
    if not key or "PASTE" in key:
        raise SystemExit("openai_key.txt still has the placeholder.")
    return key


client = OpenAI(api_key=_load_key())

MODEL = "gpt-4o"


# ---------------------------------------------------------------------------
# Tool implementations (sync, blocking — fine for Telegram polling)
# ---------------------------------------------------------------------------
def _tool_refresh_report(username):
    """Re-pull the Diameter report and re-derive connection status."""
    try:
        # Bust the cache (st.cache_data not in play here — we call API directly)
        minitron_client.load_port_analysis_db()
        result = minitron_client.search_username(username)
        if not result:
            return {"success": False, "error": "no response"}
        report = minitron_client.generate_initial_report(result)
        return {"success": True, "report": report, "raw_status": result.get("status")}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _tool_scan_devices(username):
    try:
        return onu_scan(username) or {"success": False, "error": "no response"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _tool_get_wifi(username):
    try:
        return onu_wifi(username) or {"success": False, "error": "no response"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _tool_change_wifi(username, ssid=None, password=None):
    try:
        return onu_change_wifi(username, ssid, password) or {"success": False, "error": "no response"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _tool_traffic(username):
    try:
        return get_traffic(username) or {"success": False, "error": "no response"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# Tool schemas for OpenAI
# ---------------------------------------------------------------------------
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "refresh_report",
            "description": "Re-pull the customer's Diameter/ONU report to get fresh status.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scan_devices",
            "description": "List devices currently connected to the customer's router.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wifi_details",
            "description": "Get the customer's current WiFi SSID and password.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "change_wifi",
            "description": "Change the customer's WiFi SSID and/or password. Only call after user explicitly asks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ssid": {"type": "string", "description": "New SSID (omit to keep)"},
                    "password": {"type": "string", "description": "New password, min 8 chars (omit to keep)"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_traffic",
            "description": "Get a single snapshot of the customer's current upload/download speed in Mbps.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]


def _execute_tool(name, args, username):
    log.info(f"tool={name} args={args} user={username}")
    if name == "refresh_report":
        return _tool_refresh_report(username)
    if name == "scan_devices":
        return _tool_scan_devices(username)
    if name == "get_wifi_details":
        return _tool_get_wifi(username)
    if name == "change_wifi":
        return _tool_change_wifi(username, args.get("ssid"), args.get("password"))
    if name == "get_traffic":
        return _tool_traffic(username)
    return {"success": False, "error": f"unknown tool {name}"}


# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------
def build_system_prompt(username, initial_report):
    return f"""You are TRON, an ISP customer support agent for a Nigerian fiber ISP.

The customer you are speaking with has username: {username}

Here is their current account + connection report:
---
{initial_report}
---

CUSTOMER'S CURRENT PLANS (for upgrades / questions):
- FiberMax Home: 50 Mbps at ₦24,083/month
- FiberMax LitePlus: 20 Mbps at ₦17,043/month
- FiberMax Home Extra: 75 Mbps at ₦31,361/month
- FiberMax Ultra: 100 Mbps at ₦52,427/month
- FiberMax Ultimate: 145 Mbps at ₦70,395/month
- FiberMax Ultimate+: 220 Mbps at ₦92,848/month
- AirFiber Home: 50 Mbps at ₦24,083/month
- FibreHome-OutsideLagos: 50 Mbps at ₦24,083/month

RULES:
1. Be concise. Telegram messages should be short — no walls of text.
2. If the report says OFFLINE, walk them through physical checks first (power, cables, router lights). Do NOT attempt ONU operations while offline.
3. Only call change_wifi when the user explicitly asks to change SSID or password.
4. If you're about to do an ONU operation, first say "One moment…" then call the tool.
5. Never dump raw JSON. Translate tool results into plain language.
6. If the user asks to speak to a human, offer to raise a support ticket.
7. Use ₦ for currency. Use Mbps for speeds.
8. Keep it friendly but professional. Emojis are fine sparingly.

You can call these tools:
- refresh_report    — re-pull fresh diagnostics
- scan_devices      — list connected devices
- get_wifi_details  — retrieve current SSID/password
- change_wifi       — change SSID or password
- get_traffic       — single traffic snapshot
"""


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def chat(username, initial_report, history, user_message, max_iterations=5):
    """
    Run one turn of the agent loop.

    Args:
        username:        Diameter username
        initial_report:  structured report string (from generate_initial_report)
        history:         list of prior messages (role/content dicts), no system
        user_message:    the new user text
        max_iterations:  safety cap on tool-call rounds

    Returns:
        {"reply": str, "new_history": [...], "tool_log": [...]}
    """
    messages = [{"role": "system", "content": build_system_prompt(username, initial_report)}]
    messages.extend(history)
    messages.append({"role": "user", "content": user_message})

    tool_log = []

    for _ in range(max_iterations):
        resp = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )
        choice = resp.choices[0].message

        # No tool call → done
        if not choice.tool_calls:
            reply = choice.content or "(no response)"
            messages.append({"role": "assistant", "content": reply})
            # Strip system prompt from what we return as "history"
            return {
                "reply": reply,
                "new_history": messages[1:],  # drop system
                "tool_log": tool_log,
            }

        # Tool calls → execute each, append results, loop again
        messages.append({
            "role": "assistant",
            "content": choice.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in choice.tool_calls
            ],
        })

        for tc in choice.tool_calls:
            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments) if tc.function.arguments else {}
            except Exception:
                args = {}
            result = _execute_tool(name, args, username)
            tool_log.append({"tool": name, "args": args, "result_ok": result.get("success", False)})
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result, default=str)[:4000],  # cap for safety
            })

    # Hit max iterations — ask model to summarize
    messages.append({
        "role": "user",
        "content": "Please summarize what you found in plain language.",
    })
    final = client.chat.completions.create(model=MODEL, messages=messages)
    reply = final.choices[0].message.content or "I ran out of steps — please try again."
    messages.append({"role": "assistant", "content": reply})
    return {"reply": reply, "new_history": messages[1:], "tool_log": tool_log}
