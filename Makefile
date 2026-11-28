# BrewPOS admin tasks. Run `make help` to list targets.
#
# Prereq: the `brew` bucket and a DB credential already exist in Capella,
# and .env is filled in (cp .env.example .env).

VENV   := .venv
PYTHON := $(VENV)/bin/python
PIP    := $(VENV)/bin/pip
COUNT  ?= 30
INDEX_WAIT ?= 20
EDGE_COMPOSE := docker compose -f edge-server/docker-compose.yml

.DEFAULT_GOAL := help
.PHONY: help venv install test setup seed orders bootstrap sync-deploy sync images edge-pull edge-config edge-up edge-down edge-logs offline online dev pitch-video pitch-stills media-infra publish-pitch clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

$(PYTHON):
	python3 -m venv $(VENV)

venv: $(PYTHON) ## Create the Python virtualenv (.venv)

install: $(PYTHON) ## Install Python dependencies into .venv
	$(PIP) install -r requirements.txt

.env:
	@echo "Missing .env - run: cp .env.example .env  and fill in the Capella values" && exit 1

test: .env ## Check every connection in .env and report which ones fail
	$(PYTHON) scripts/test_connections.py

setup: .env ## Create the `pos` scope, collections and indexes in the bucket
	$(PYTHON) scripts/setup_capella.py

seed: .env ## Load data/samples/*.json into the collections
	$(PYTHON) scripts/seed_data.py

orders: .env ## Generate extra order history (COUNT=30 by default)
	$(PYTHON) scripts/generate_orders.py --count $(COUNT)

bootstrap: install setup ## install + setup + wait for indexes + seed
	@echo "Waiting $(INDEX_WAIT)s for index builds to finish..."
	@sleep $(INDEX_WAIT)
	$(MAKE) seed

sync-deploy: .env ## Put sync-functions.js on the `pos` App Endpoint: API upload with CAPELLA_API_KEY, else clipboard walkthrough
	$(PYTHON) scripts/deploy_sync_functions.py $(if $(DRY),--dry-run)

sync: .env ## Verify all 8 sync functions + restart Edge Server (existing docs need a Resync in Capella; re-seeding can't re-channel them)
	$(PYTHON) scripts/deploy_sync_functions.py --if-key
	$(PYTHON) scripts/verify_sync_function.py
	@if docker ps --format '{{.Names}}' | grep -qx brewpos-edge-server; then \
		echo "Restarting Edge Server to re-pull..."; docker restart brewpos-edge-server >/dev/null; fi

images: ## Generate a local photo per menu item (Apple Silicon, Z-Image-Turbo via mflux); FORCE=1 / ONLY=DRINK_001,... - then make seed
	@test -x .venv-images/bin/python || { python3.11 -m venv .venv-images && .venv-images/bin/pip install -q mflux; }
	.venv-images/bin/python scripts/generate_menu_images.py $(if $(FORCE),--force) $(if $(ONLY),--only $(ONLY))

edge-pull: ## Pull the latest Edge Server + Caddy proxy Docker images
	$(EDGE_COMPOSE) pull

edge-config: .env ## Generate edge-server/etc/config.json + users.json from .env (FORCE=1 to overwrite)
	$(PYTHON) scripts/generate_edge_config.py $(if $(FORCE),--force)

edge-up: ## Start Edge Server + proxy (needs edge-config first)
	@test -f edge-server/etc/config.json -a -f edge-server/etc/users.json || \
		{ echo "Missing edge-server/etc/config.json or users.json - run: make edge-config"; exit 1; }
	$(EDGE_COMPOSE) up -d

edge-down: ## Stop Edge Server + proxy
	$(EDGE_COMPOSE) down

edge-logs: ## Follow Edge Server logs
	$(EDGE_COMPOSE) logs -f edge-server

offline: .env ## Demo: cut Edge Server's link to Capella - the store keeps working locally
	@$(PYTHON) scripts/edge_wan.py offline

online: .env ## Demo: reconnect Edge Server to Capella - offline writes flush upstream
	@$(PYTHON) scripts/edge_wan.py online

EDGE_FILES := edge-server/etc/config.json edge-server/etc/users.json

# Generated only when missing; `make edge-config FORCE=1` regenerates.
$(EDGE_FILES): | .env
	$(PYTHON) scripts/generate_edge_config.py

# Re-runs npm install only when package-lock.json is newer than the install.
webapp/node_modules/.package-lock.json: webapp/package-lock.json
	cd webapp && npm install

dev: $(EDGE_FILES) webapp/node_modules/.package-lock.json ## Start the demo: Edge Server + proxy, npm install if needed, then the web app
	$(EDGE_COMPOSE) up -d
	@$(PYTHON) scripts/wait_for_edge.py
	@echo ""
	@echo "  Web app:  http://localhost:5173"
	@echo "  First time in this browser: open https://localhost:8443 and accept the"
	@echo "  certificate warning (or enable chrome://flags/#allow-insecure-localhost)."
	@echo "  Logins: README.md > Device credentials (e.g. register-1 / Register2026!)."
	@echo "  Ctrl-C stops the web app; Edge Server keeps running (make edge-down stops it)."
	@echo ""
	cd webapp && npm run dev

# ---- narrated pitch video (pitch/) ------------------------------------------------------------------
PITCH_PY := .venv-pitch/bin/python
DEMO_VIDEO ?= $(HOME)/Desktop/MongoDB-Disco-Demo.mov

$(PITCH_PY):
	python3 -m venv .venv-pitch && .venv-pitch/bin/pip install -q playwright

pitch-video: $(PITCH_PY) ## Render the narrated pitch (Google Chirp 3 HD Orus; needs gcloud login + GOOGLE_TTS_PROJECT) -> pitch/out/
	$(PITCH_PY) scripts/render_pitch_video.py --tts google --demo "$(DEMO_VIDEO)" $(ARGS)

pitch-stills: $(PITCH_PY) ## Preview frames without rendering, e.g. make pitch-stills ARGS='arch-3+2,d-sync2+4'
	$(PITCH_PY) scripts/render_pitch_video.py --tts google --demo "$(DEMO_VIDEO)" --stills "$(ARGS)"

media-infra: ## Create the S3 bucket + CloudFront distribution that host the pitch (once; Terraform, needs AWS sign-in)
	terraform -chdir=infra/media init -input=false
	terraform -chdir=infra/media apply

publish-pitch: ## Upload the rendered pitch and its watch page to S3/CloudFront; prints the link to share
	python3 scripts/publish_pitch.py

clean: ## Remove the virtualenvs (.venv, .venv-images, .venv-pitch)
	rm -rf $(VENV) .venv-images .venv-pitch
