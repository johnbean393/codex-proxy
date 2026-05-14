# Codex Proxy

A reverse proxy that relays [OpenAI Codex CLI](https://developers.openai.com/codex) requests through a server outside mainland China, so you can use Codex normally without a VPN.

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

### 3. Activate the proxy

```bash
python3 main.py --location CN
```

### 4. Use Codex

```bash
codex
```

That's it — Codex traffic now routes through the proxy. Your normal OpenAI authentication is forwarded transparently.

### Switching back to direct mode

```bash
python3 main.py --reset
```

## License

MIT
