include .env
export

.PHONY: up down logs healthz build

up:
	docker compose up -d

down:
	docker compose down

build:
	docker compose build

logs:
	docker compose logs -f

healthz:
	curl -s https://$(CODEX_PROXY_DOMAIN)/healthz
