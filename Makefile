.PHONY: up down logs ps restart fresh model test smoke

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

# Safe to rerun: Ollama reuses the named ollama-models volume.
model:
	docker compose exec ollama ollama pull qwen2.5:3b

# Tests use temporary Chroma databases; no model download or project edits occur.
test:
	docker compose run --rm --no-deps -v ./:/app indexer python -m unittest discover -s tests -v

# The demo target is a one-shot Python program, not a long-running service.
smoke:
	docker compose run --rm --no-deps target-app
