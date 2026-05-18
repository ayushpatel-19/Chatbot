# ══════════════════════════════════════════════════════
#  Makefile — Universal AI Intelligence Engine (Docker)
# ══════════════════════════════════════════════════════

.PHONY: help build up down logs restart pull-model check-pg clean

help:
	@echo ""
	@echo "  make check-pg    ← Run this FIRST — checks PostgreSQL can be reached"
	@echo "  make build       Build all Docker images"
	@echo "  make up          Start all services (detached)"
	@echo "  make down        Stop and remove containers"
	@echo "  make logs        Tail logs for all services"
	@echo "  make restart     Restart all services"
	@echo "  make pull-model  Pull the Ollama LLM model (llama3.1:8b)"
	@echo "  make clean       Remove containers, volumes, and images"
	@echo ""

# Verify PostgreSQL on the host accepts connections from Docker's subnet
check-pg:
	@echo "Checking if PostgreSQL is reachable from Docker..."
	@docker run --rm --add-host=host.docker.internal:host-gateway postgres:16-alpine \
	  pg_isready -h host.docker.internal -p 5432 -U ai_user \
	  && echo "" \
	  && echo "✅  PostgreSQL is reachable. You are good to run: make up" \
	  || (echo "" && echo "❌  Cannot reach PostgreSQL. Fix with these two steps on your server:" \
	      && echo "" \
	      && echo "  1. Allow Docker subnet in pg_hba.conf — add this line:" \
	      && echo "     host  ai_engine  ai_user  172.17.0.0/16  md5" \
	      && echo "" \
	      && echo "  2. Make PostgreSQL listen on all interfaces in postgresql.conf:" \
	      && echo "     listen_addresses = '*'" \
	      && echo "" \
	      && echo "  3. Reload PostgreSQL:" \
	      && echo "     sudo systemctl reload postgresql" \
	      && echo "" && exit 1)

build:
	docker compose build --no-cache

up:
	docker compose up -d
	@echo ""
	@echo "✅  Stack is running."
	@echo "    Frontend → http://localhost:10080"
	@echo "    Grafana  → http://localhost:3001"
	@echo "    Prometheus → http://localhost:9090"
	@echo ""

down:
	docker compose down

logs:
	docker compose logs -f

restart:
	docker compose restart

pull-model:
	@echo "Pulling the configured Ollama model into the Ollama container..."
	docker compose exec ollama ollama pull $${OLLAMA_MODEL:-phi3}

clean:
	docker compose down -v --rmi local
	@echo "All containers, volumes, and local images removed."
