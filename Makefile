.PHONY: build up down restart logs clean watch

build:
	docker compose build

up:
	docker compose up -d

down:
	docker compose down

restart:
	docker compose down
	docker compose up -d

logs:
	docker compose logs -f

watch:
	docker compose watch

clean:
	docker compose down -v
