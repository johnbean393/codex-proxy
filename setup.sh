#!/usr/bin/env bash
# Provision a fresh Ubuntu 22.04 ECS instance for codex-proxy.
# Usage: bash setup.sh [DOMAIN]
set -euo pipefail

DOMAIN="${1:-}"

echo "==> Installing Docker Engine + Compose plugin"
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

echo "==> Cloning codex-proxy repo"
cd ~
if [ ! -d codex-proxy ]; then
    git clone https://github.com/johnbean393/codex-proxy.git codex-proxy
fi
cd codex-proxy

echo "==> Generating .env"

if [ -z "$DOMAIN" ]; then
    read -rp "Enter your proxy domain (e.g. codex-proxy.example.com): " DOMAIN
fi

cat > .env <<EOF
CODEX_PROXY_DOMAIN=${DOMAIN}
CODEX_PROXY_TOKEN=
EOF

echo ""
echo "Generated .env:"
echo "  CODEX_PROXY_DOMAIN=${DOMAIN}"
echo ""

echo "==> Building and starting proxy with Docker Compose"
sudo docker compose build
sudo docker compose up -d

echo ""
echo "Done! Next steps:"
echo "  1. Visit https://${DOMAIN}/admin to set up your admin account"
echo "  2. Add users via the admin panel — each gets a unique token"
echo "  3. Test with: curl https://${DOMAIN}/healthz"
echo ""
echo "  Forward proxy available at http://${DOMAIN}:3128"
echo "  Set https_proxy=http://codex:\$CODEX_PROXY_TOKEN@${DOMAIN}:3128"
