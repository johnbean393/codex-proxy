# Codex Proxy

A self-hosted HTTPS reverse proxy that relays [OpenAI Codex CLI](https://developers.openai.com/codex) requests through a server outside mainland China, allowing normal Codex usage without a VPN. Supports multiple users with per-user tokens and an admin dashboard.

```
Codex CLI (laptop in China)
  → HTTPS →
codex-proxy.pattonlai.com (Alibaba Cloud Singapore)
  → HTTPS →
chatgpt.com / api.openai.com / auth.openai.com
```

## Architecture

- **Server:** Caddy 2 reverse proxy + Python (FastAPI) auth service, running in Docker
- **Auth service:** Validates per-user tokens, logs requests, serves admin UI
- **Database:** SQLite (persisted in a Docker volume)
- **Client:** Python script that toggles `~/.codex/config.toml` between direct OpenAI and proxied mode
- **Auth:** Each user gets a unique proxy token. Codex's native OpenAI auth is forwarded transparently.

## Prerequisites

- An Alibaba Cloud International account (or any VPS with a public IP)
- A domain name with DNS you control
- Python 3.8+ on your laptop (for the client script)

## Server Setup

### 1. Create the ECS Instance

- **Region:** Singapore (ap-southeast-1)
- **Instance:** `ecs.t6-c1m1.large` (2 vCPU, 2 GiB) or `ecs.t6-c1m2.small` (1 vCPU, 1 GiB)
- **OS:** Ubuntu 22.04 LTS
- **Storage:** 20 GB ESSD system disk
- **Network:** VPC with public IP or Elastic IP

### 2. Security Group

Allow inbound TCP on these ports only:

| Port | Purpose |
|------|---------|
| 22   | SSH     |
| 80   | HTTP (Let's Encrypt ACME challenge) |
| 443  | HTTPS   |

### 3. DNS

Create an A record pointing your chosen subdomain to the instance's public IP:

```
codex-proxy.pattonlai.com  →  <ECS_PUBLIC_IP>
```

### 4. Deploy

SSH into the instance and run:

```bash
git clone https://github.com/johnbean393/codex-proxy.git ~/codex-proxy
cd ~/codex-proxy
bash setup.sh codex-proxy.pattonlai.com
```

The script installs Docker, writes `.env`, builds the containers, and starts the service.

### 5. First-Time Admin Setup

Visit `https://codex-proxy.pattonlai.com/admin` — you'll be prompted to create your admin username and password on first use. Once set up, you can manage users from the dashboard.

### 6. Verify

```bash
curl https://codex-proxy.pattonlai.com/healthz
# → ok
```

## Admin Dashboard

The admin panel at `/admin` provides:

- **User management:** Add, disable, delete users; regenerate tokens
- **Usage stats:** Request counts per user (today, 7-day, all-time)
- **Settings:** Change admin username/password at any time

### Adding a User

1. Click "Add User" and enter a name (e.g. `alice`)
2. Copy the generated token and send it to the user
3. The user exports it as `CODEX_PROXY_TOKEN` on their machine

## Migrating from Single-Token Setup

If you're upgrading from the old single-token setup:

1. Keep your existing `CODEX_PROXY_TOKEN` in `.env`
2. Run `docker compose build && docker compose up -d`
3. On first boot, the app automatically creates a user named `self` with your old token
4. Visit `/admin` to set up your admin credentials
5. Your existing token continues to work — no client-side changes needed

## Client Setup

### 1. Install dependency

```bash
pip install tomlkit
```

### 2. Set the proxy token in your shell profile

Add to `~/.zshrc` or `~/.bashrc`:

```bash
export CODEX_PROXY_TOKEN="<token-from-admin-panel>"
```

### 3. Switch to CN mode

```bash
python3 main.py --location CN --proxy-url https://codex-proxy.pattonlai.com/v1
```

This updates `~/.codex/config.toml` to route Codex through the proxy. Then run Codex normally:

```bash
codex
```

### 4. Switch back to US mode

```bash
python3 main.py --reset
```

## Sharing the Proxy with a Friend

If you've already deployed the proxy, onboarding someone else takes two steps — they don't need their own server.

### Step 1: Create a token for them (admin)

1. Go to `https://<your-domain>/admin` and log in
2. Click **Add User**, enter a name (e.g. `alice`)
3. Copy the generated token and send it to your friend securely

### Step 2: Connect to the proxy (friend)

1. Clone the repo (only the client script and `requirements.txt` are needed):

```bash
git clone https://github.com/johnbean393/codex-proxy.git
cd codex-proxy
pip install -r requirements.txt
```

2. Set the proxy token in your shell profile (`~/.zshrc` or `~/.bashrc`):

```bash
export CODEX_PROXY_TOKEN="<the-token-you-were-given>"
```

3. Activate proxy mode:

```bash
python3 main.py --location CN
```

4. Use Codex normally — all traffic now routes through the proxy.

To switch back to direct OpenAI access:

```bash
python3 main.py --reset
```

### What friends do NOT need

- **No VPS or server setup** — they use your existing deployment
- **No admin account** — just the proxy token
- **No changes to their OpenAI auth** — the proxy only gates relay access; their normal OpenAI credentials are forwarded transparently

### Managing users

From the `/admin` dashboard you can disable, re-enable, regenerate, or delete any user's token, and view per-user request stats.

## How It Works

The client script creates a custom model provider in `~/.codex/config.toml`:

```toml
profile = "cn"

[profiles.cn]
model_provider = "cn-proxy"

[model_providers.cn-proxy]
name = "OpenAI via proxy"
base_url = "https://codex-proxy.pattonlai.com/v1"
requires_openai_auth = true
env_http_headers = {X-Proxy-Token = "CODEX_PROXY_TOKEN"}
request_max_retries = 4
stream_max_retries = 10
stream_idle_timeout_ms = 300000
```

Request flow:
1. Codex CLI sends requests to the proxy with `X-Proxy-Token` header
2. Caddy calls the auth service to validate the token and log the request
3. If valid, the request is forwarded to the appropriate upstream (chatgpt.com, api.openai.com, or auth.openai.com)
4. `X-Proxy-Token` is stripped before reaching the upstream

## Proxy Routes

| Client Path | Upstream | Purpose |
|-------------|----------|---------|
| `/v1/*` | `chatgpt.com/backend-api/codex/...` | Codex API (ChatGPT backend) |
| `/api/*` | `api.openai.com/...` | OpenAI API (models, completions) |
| `/oauth/*` | `auth.openai.com/oauth/...` | OAuth flows |
| `/admin` | Auth service | Admin dashboard |
| `/healthz` | — | Health check |

## Testing from China

Before traveling, verify reachability from Chinese networks:

- https://www.itdog.cn/ — ping/HTTP test from multiple Chinese ISPs
- https://www.boce.com/ — HTTP availability check
- https://ping.chinaz.com/ — ping from China Telecom/Unicom/Mobile

Test your `/healthz` endpoint and confirm reasonable latency from major ISPs.

## Fallback: Multiple Regions

If Singapore degrades for your ISP, deploy a second instance in Hong Kong or Tokyo:

```bash
python3 main.py --location CN --proxy-url https://codex-proxy-hk.yourdomain.com/v1
```

## Security Notes

- Each user gets a unique proxy token — revoke individual access without affecting others
- Use `env_http_headers` (reads from environment) rather than `http_headers` (plaintext in config) to avoid leaking the token in dotfiles or backups
- The security group should expose only ports 22, 80, and 443
- The admin panel is protected by username/password authentication with bcrypt-hashed passwords
- The auth service is internal-only for token verification (`/internal/*` is blocked from external access)

## Makefile Targets

```
make up       — start the proxy
make down     — stop the proxy
make build    — rebuild containers
make logs     — tail container logs
make healthz  — check /healthz endpoint
```

## Cost

An Alibaba Cloud burstable instance (`ecs.t6`) in Singapore costs approximately $5–15/month pay-as-you-go with minimal bandwidth usage. A reverse proxy uses negligible CPU and memory.

## License

MIT
