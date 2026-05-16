#!/bin/sh
set -e

if [ -n "$CODEX_PROXY_TOKEN" ]; then
    echo "==> Generating htpasswd for forward proxy auth"
    htpasswd -bc /etc/tinyproxy/htpasswd codex "$CODEX_PROXY_TOKEN"
else
    echo "!!! WARNING: CODEX_PROXY_TOKEN not set — forward proxy will fail auth"
fi

echo "==> Starting tinyproxy on :3128"
exec tinyproxy -d
