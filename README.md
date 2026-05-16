# Codex Proxy

A reverse proxy that relays [OpenAI Codex CLI](https://developers.openai.com/codex) requests through a server outside mainland China, so you can use Codex normally without a VPN.

## What it does

The proxy handles two things:

1. **Model API (reverse proxy on :443)** — Routes `/v1/*` model requests through Caddy to chatgpt.com with token-based auth. This makes `codex` CLI model calls work.

2. **TUI features (forward proxy on :3128)** — A tinyproxy HTTP forward proxy that tunnels all other Codex TUI traffic (plugins, connectors, apps list, rate limits, account info) to chatgpt.com. The Codex app needs this to get past the loading screen.

## Getting Started

Ask the proxy owner for a **proxy token**, then follow these steps.

### 1. Clone and install

```bash
git clone https://github.com/johnbean393/codex-proxy.git
cd codex-proxy
pip install -r requirements.txt
```

### 2. Set your token

Add to `~/.zshrc` or `~/.bashrc`:

```bash
export CODEX_PROXY_TOKEN="<your-token>"
```

Then reload your shell (`source ~/.zshrc`) or open a new terminal.

### 3. Set the forward proxy for TUI features

The Codex TUI (the desktop app) needs additional HTTP forward proxy to reach chatgpt.com for features like the plugin catalog, app list, and rate limits. Add this to your shell config:

```bash
export https_proxy="http://codex:${CODEX_PROXY_TOKEN}@codex-proxy.pattonlai.com:3128"
```

> **Note:** Replace `codex-proxy.pattonlai.com` with your actual proxy domain, and port 3128 if different.

### 4. Activate the proxy

```bash
python3 main.py --location CN
```

### 5. Use Codex

For the CLI (model calls only — already works without the forward proxy):
```bash
codex
```

For the desktop app (needs the forward proxy for TUI):
```bash
# Make sure https_proxy is set in your environment, then launch the app
open /Applications/Codex.app
```

Or create a convenient alias:
```bash
alias codex-app='https_proxy="http://codex:${CODEX_PROXY_TOKEN}@codex-proxy.pattonlai.com:3128" open /Applications/Codex.app'
```

### Switching back to direct mode

```bash
python3 main.py --reset
```

## Server Setup

See [setup.sh](setup.sh) for automated provisioning on a fresh Ubuntu 22.04 instance.

```bash
bash setup.sh codex-proxy.example.com
```

After setup:
1. Visit `https://<domain>/admin` to create your admin account
2. Add users via the admin panel
3. Make sure port **3128** is open in your cloud firewall for the forward proxy

## Architecture

```
                         ┌──────────────────────────────────┐
                         │     codex-proxy server (VPS)     │
                         │                                  │
  Model API ─────────────▶ Caddy :443 ────▶ chatgpt.com    │
  (reverse proxy)         │   (auth + rewrite)              │
                          │                                  │
  TUI / plugins / apps ──▶ tinyproxy :3128 ──▶ chatgpt.com │
  (forward proxy)         │   (CONNECT tunnel)              │
                          │                                  │
  Admin UI ──────────────▶ FastAPI :8000                    │
                          │   (user / token mgmt)           │
                          └──────────────────────────────────┘
```

## License

MIT
