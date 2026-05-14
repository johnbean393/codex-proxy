#!/usr/bin/env python3
"""Enable or disable Codex proxy mode for use from China."""

import argparse
import datetime
import pathlib
import shutil
import sys

import tomlkit


CONFIG_PATH = pathlib.Path.home() / ".codex" / "config.toml"

DEFAULT_PROXY_URL = "https://codex-proxy.pattonlai.com/v1"


def get_table(parent, key):
    if key not in parent:
        parent[key] = tomlkit.table()
    return parent[key]


def inline_table(items):
    t = tomlkit.inline_table()
    for k, v in items.items():
        t[k] = v
    return t


def backup_config():
    """Back up existing config, return parsed doc."""
    if CONFIG_PATH.exists():
        raw = CONFIG_PATH.read_text()
        doc = tomlkit.parse(raw)

        timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = CONFIG_PATH.with_suffix(f".toml.backup-{timestamp}")
        shutil.copy2(CONFIG_PATH, backup)
        print(f"Backed up config to: {backup}")
        return doc
    return None


def reset_config():
    """Remove proxy config and restore Codex to default."""
    doc = backup_config()
    if doc is None:
        print("Nothing to reset -- config does not exist.")
        return

    if "profile" in doc:
        del doc["profile"]

    if "profiles" in doc:
        profiles = doc["profiles"]
        if "cn" in profiles:
            del profiles["cn"]
        if not profiles:
            del doc["profiles"]

    if "model_providers" in doc:
        providers = doc["model_providers"]
        if "cn-proxy" in providers:
            del providers["cn-proxy"]
        if not providers:
            del doc["model_providers"]

    CONFIG_PATH.write_text(tomlkit.dumps(doc))
    print("Reset complete -- proxy config removed.")
    print(f"Updated {CONFIG_PATH}")


def enable_proxy(proxy_url):
    """Add proxy provider and activate the CN profile."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    doc = backup_config()
    if doc is None:
        doc = tomlkit.document()

    profiles = get_table(doc, "profiles")
    if "cn" not in profiles:
        profiles["cn"] = tomlkit.table()
    profiles["cn"]["model_provider"] = "cn-proxy"

    providers = get_table(doc, "model_providers")
    if "cn-proxy" not in providers:
        providers["cn-proxy"] = tomlkit.table()

    proxy = providers["cn-proxy"]
    proxy["name"] = "OpenAI via proxy"
    proxy["base_url"] = proxy_url.rstrip("/")
    proxy["requires_openai_auth"] = True
    proxy["env_http_headers"] = inline_table({"X-Proxy-Token": "CODEX_PROXY_TOKEN"})
    proxy["request_max_retries"] = 4
    proxy["stream_max_retries"] = 10
    proxy["stream_idle_timeout_ms"] = 300000

    doc["profile"] = "cn"

    CONFIG_PATH.write_text(tomlkit.dumps(doc))
    print(f"Codex now routing through proxy: {proxy_url}")
    print()
    print("Make sure CODEX_PROXY_TOKEN is set in your shell environment:")
    print('  export CODEX_PROXY_TOKEN="your-token-here"')
    print(f"Updated {CONFIG_PATH}")


def main():
    parser = argparse.ArgumentParser(
        description="Enable or disable Codex proxy for use from China"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--location",
        choices=["CN", "cn"],
        help="Enable proxy mode",
    )
    group.add_argument(
        "--reset",
        action="store_true",
        help="Remove proxy config and restore Codex to default",
    )
    parser.add_argument(
        "--proxy-url",
        default=DEFAULT_PROXY_URL,
        help=f"Proxy base URL (default: {DEFAULT_PROXY_URL})",
    )
    args = parser.parse_args()

    if args.reset:
        reset_config()
    else:
        enable_proxy(args.proxy_url)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
