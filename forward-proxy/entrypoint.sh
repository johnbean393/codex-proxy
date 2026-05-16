#!/bin/bash
set -e

if [ -n "$CODEX_PROXY_TOKEN" ]; then
    echo "==> Generating htpasswd for squid forward proxy auth"
    htpasswd -bc /etc/squid/passwords codex "$CODEX_PROXY_TOKEN"
else
    echo "!!! WARNING: CODEX_PROXY_TOKEN not set — forward proxy will fail auth"
fi

# Initialize squid cache dirs (required even if not caching)
squid -z -f /etc/squid/squid.conf 2>/dev/null || true

echo "==> Starting squid on :3128"
exec squid -NYCd 1 -f /etc/squid/squid.conf