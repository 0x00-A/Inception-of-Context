.PHONY: start up down logs ps restart fresh model test smoke

# Default: start the app and ensure the local LLM is available.
start: up model

up:
	docker compose up -d --build indexer

down:
	docker compose down --remove-orphans

logs:
	docker compose logs -f

ps:
	docker compose ps

restart: down up

# Restarts containers but deliberately keeps .chroma and ollama-models.
fresh: down up

# Pull only on the first run; later starts reuse the ollama-models volume.
model:
	docker compose exec -T ollama ollama show qwen2.5:3b || docker compose exec -T ollama ollama pull qwen2.5:3b

# Tests use temporary Chroma databases; no model download or project edits occur.
test:
	docker compose run --rm --no-deps -v ./:/app indexer python -m unittest discover -s tests -v

# The demo target is a one-shot Python program, not a long-running service.
smoke:
	docker compose run --rm --no-deps target-app
