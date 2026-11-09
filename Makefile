.PHONY: up down logs ps restart

up:
	docker compose up -d --build

down:
	docker compose down --remove-orphans

logs:
	docker compose logs -f

ps:
	docker compose ps

restart: down up
