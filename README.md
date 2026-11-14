# ⚡ TRON — AI Fiber Support Agent

TRON is an AI-powered customer support agent for fiber optic ISPs. It connects to the **MINITRON NMS** (Network Management System) to retrieve real-time network data and uses **OpenAI GPT-4** to communicate naturally with customers.

TRON is available in two interfaces:
1. **Streamlit Web App** — For support agents (internal dashboard).
2. **Telegram Bot** — For end-customers (self-service chat).

## How It Works
```
Agent UI → OpenAI GPT-4 → Function Calls → MINITRON NMS
```

### Telegram (Customer Self-Service)


```
Telegram Customer → Auth (OTP/Bypass) → OpenAI GPT-4 → Function Calls → MINITRON NMS
```
TRON receives a username, pulls a full diagnostic report from MINITRON, and caches everything in a single call. When customers ask questions, the AI decides which tools to use — scanning devices, checking traffic, managing WiFi — all through the MINITRON API.

## What It Can Do

| Capability | Description |
|------------|-------------|
| **Connection Diagnostics** | Detects online/offline status, LOS (Loss of Signal), poor signal, general downtime |
| **Live Traffic Monitoring** | 60-second bandwidth stream showing download/upload speeds and plan usage percentage |
| **WiFi Management** | View current SSID and password; change either or both remotely |
| **Device Scanning** | List all devices connected to the customer's network with hostname and IP |
| **Account Lookup** | Plan details, speed tier, subscription status, expiry date, pricing |
| **Plan Comparison** | Reference available plans with speeds and pricing for upgrades or renewals |

## Architecture

### Streamlit (Agent Dashboard)
```mermaid
flowchart TD
    subgraph Frontend ["User Interfaces"]
        direction LR
        TG["Telegram Bot<br/>(bot.py / auth.py / otp_system.py)"]
        ST["Streamlit Web App<br/>(tron_app.py)"]
    end

    LLM["OpenAI GPT-4o Engine<br/>(tron_agent.py — NLU & Intent Routing)"]

    subgraph Tools ["Function Calling Layer"]
        direction LR
        T1["refresh_report"]
        T2["scan / wifi / change"]
        T3["traffic / stream"]
    end

    Lookup["Diagnostic Orchestrator (minitron_lookup.py)<br/>lookup() • initial_report() • onu_scan() • onu_wifi()<br/>onu_change_wifi() • onu_traffic() • onu_traffic_stream() • onu_extract()"]

    Client["HTTP API Client (minitron_client.py)<br/>Authenticated REST Bridge"]

    NMS[("MINITRON NMS<br/>OLT Telemetry • RADIUS Billing • CPE / ONT Control")]

    TG & ST --> LLM
    LLM --> Tools
    Tools --> Lookup
    Lookup --> Client
    Client <--> NMS
```


### Telegram (Customer Bot)

```text
┌──────────────────────────────────────────────────┐
│ Telegram App │
│ (Customer Chat) │
├──────────────────────────────────────────────────┤
│ bot.py │
│ (Telegram Handlers: /start, /help, /whoami) │
├──────────────────────────────────────────────────┤
│ auth.py │
│ (OTP Authentication + 15-min Bypass) │
├──────────────────────────────────────────────────┤
│ tron_agent.py │
│ (OpenAI GPT-4o + Tool Calling) │
├──────────────────────────────────────────────────┤
│ minitron_lookup.py │
│ (Importable API Wrappers) │
├──────────────────────────────────────────────────┤
│ minitron_client.py │
│ (HTTP API client for MINITRON NMS) │
├──────────────────────────────────────────────────┤
│ MINITRON NMS │
└──────────────────────────────────────────────────┘
```

## The MINITRON Connection

TRON gets its data through **MINITRON**, a command-line NMS client:

- **`minitron_client.py`** — Talks to the MINITRON API over HTTP. Operators type a username to get instant diagnostic answers: online/offline status, signal strength, account details, outage cause. Supports `/traffic` for bandwidth snapshots, `/live` for real-time graphs, `/scan` for router device lists, `/wifi` for password management. Token-based authentication.

- **`minitron_lookup.py`** — Wraps the client into importable Python functions: `lookup()`, `initial_report()`, `onu_traffic()`, `onu_traffic_stream()`, `onu_scan()`, `onu_wifi()`, `onu_change_wifi()`. Used by TRON to get diagnostic answers, traffic data, and manage routers programmatically.

## Authentication (Telegram Only)

The Telegram bot uses a stateful authentication flow:

1. **Unknown User** → `/start` shows an intro with 6 capabilities + WhatsApp link + asks for ISP username.
2. **Email Verification** → Bot looks up the username in Diameter, masks the email (`mac***@gmail.com`), and asks for confirmation.
3. **OTP** → A 6-digit code is emailed to the customer. Valid for 5 minutes.
4. **Bypass (Admin)** → Typing the magic string (`Ngcomgr33n@!343`) skips OTP and logs in with a **15-minute sliding session** (resets on every message).
5. **Trusted User** → Once verified, `{chat_id: username}` is saved to `trusted_users.json`. Next `/start` goes straight to TRON.

## API Calls Per Session

| Call | Count | When |
|------|-------|------|
| `initial_report()` | 1 | Startup — caches everything |
| `onu_traffic_stream()` | 1 | Chat traffic request (60s block) |
| `onu_traffic()` | ~30 | Sidebar live monitor (every 2s) |
| `onu_scan()` | On demand | Device list request |
| `onu_wifi()` | On demand | WiFi credentials request |
| `onu_change_wifi()` | On demand | WiFi change request |

## Setup

### Prerequisites
- Python 3.10+ (3.14 works)
- Ubuntu/Debian
- MINITRON API token
- OpenAI API key
- Telegram Bot Token (via [@BotFather](https://t.me/BotFather))

### 1. Install System Dependencies

```bash
sudo apt update
sudo apt install python3-venv python3-pip
```
### 2. Clone & Setup

```bash
cd ~
git clone <your-repo> telegram_tron
cd telegram_tron

# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

```

### 3. Configure Keys & Secrets

```bash
# OpenAI key
echo "sk-your-key-here" > openai_key.txt
chmod 600 openai_key.txt

# MINITRON token
echo "your-minitron-token" > ~/.minitron_token
chmod 600 ~/.minitron_token

# Telegram Bot token
echo "123456:ABC-DEF..." > bot_token.txt
chmod 600 bot_token.txt

# Email credentials (for OTP)
cat > email.json << 'EOF'
{
  "sender_email": "your_address@gmail.com",
  "sender_app_password": "abcd efgh ijkl mnop",
  "allowed_emails": []
}
EOF
chmod 600 email.json

```


**Note**: allowed_emails set to [] means "allow all" (username lookup validates ownership). Fill it with emails to restrict OTP to specific accounts.



### 4. Run the Telegram Bot

```bash
# Foreground (for testing)
python bot.py

# Background (production)
nohup python bot.py > bot_output.log 2>&1 &

# Check logs
tail -f bot_output.log

# Stop
pkill -f "bot.py"
```

### 5. Run the Streamlit App (Optional)

```bash
# Configure OpenAI for Streamlit
mkdir -p .streamlit
echo 'OPENAI_API_KEY = "your-key-here"' > .streamlit/secrets.toml

# Launch
streamlit run tron_app.py --server.port=8501 --server.address=0.0.0.0
```

## Project Structure

```text


telegram_tron/
├── bot.py                   # Telegram bot handlers (/start, /help, /whoami, /logout)
├── auth.py                  # OTP + Bypass + 15-min session management
├── tron_agent.py            # OpenAI GPT-4o + tool calling (AI brain)
├── otp_system.py            # Email OTP generation & verification
├── minitron_lookup.py       # Importable function wrappers
├── minitron_client.py       # MINITRON HTTP API client
├── tron_app.py              # Streamlit app (internal agent dashboard)
├── tron.json                # Port analysis DB (LOS/MST/MPI signatures)
├── plans.json               # ISP plans database
├── requirements.txt         # Python dependencies
├── bot_token.txt            # Telegram bot token (gitignored)
├── openai_key.txt           # OpenAI API key (gitignored)
├── email.json               # OTP sender credentials (gitignored)
├── trusted_users.json       # Verified users {chat_id: username} (gitignored)
├── otp_store.json           # Active OTPs (gitignored, auto-created)
├── bypass_audit.log         # Bypass login audit trail (gitignored)
└── .streamlit/
    └── secrets.toml         # OpenAI key for Streamlit (gitignored)
```


## Environment Variables & Secrets

| Variable | Location | Purpose |
| :--- | :--- | :--- |
| `OPENAI_API_KEY` | `openai_key.txt` (bot) / `.streamlit/secrets.toml` (app) | OpenAI authentication |
| `MINITRON_TOKEN` | `~/.minitron_token` | MINITRON NMS authentication |
| `TELEGRAM_BOT_TOKEN` | `bot_token.txt` | Telegram bot authentication |
| `TRON_BYPASS_PASSWORD` | *(Optional env var)* | Override the default bypass string |
| `GMAIL_APP_PASSWORD` | `email.json` → `sender_app_password` | OTP email delivery |

## Supported Routers

* Huawei GPON/EPON
* ZTE GPON/EPON
* C-Data EPON/GPON

## Telegram Bot Commands

| Command | Description |
| :--- | :--- |
| `/start` | Begin or restart — shows intro (new) or welcome-back (trusted) |
| `/whoami` | Show current binding (username, name, email, verified date) |
| `/logout` | Sign out and clear session |
| `/help` | Show command menu |

## Troubleshooting Flow

| Issue | TRON Response |
| :--- | :--- |
| **LOS / Red Light** | Physical checks → Escalate to field tech |
| **Slow Speed** | Auto-start 60s traffic stream → Check devices → Check Wi-Fi security |
| **Wi-Fi Issues** | Scan devices → View/change credentials |
| **Account Expired** | Notify customer → Show plan options |
| **General Downtime** | Inform of known outage → No troubleshooting needed |

## Security Notes

* **OTP Store:** `otp_store.json` is file-based and safe for concurrent access (single-writer pattern per request). OTPs are burned on successful use.
* **Bypass Password:** Never logged in plaintext. Every use writes to `bypass_audit.log` with `timestamp` + `chat_id` + `username`.
* **Trusted Users:** `trusted_users.json` stores `{chat_id: {username, full_name, email, verified_at, expires_at}}`. Bypass users get `expires_at = now + 15min` (sliding), while OTP users get `expires_at = null` (permanent).
* **Tokens:** All `*.txt` credential files should have `chmod 600` permissions and be excluded via `.gitignore`.

## License

MIT





