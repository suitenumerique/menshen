# /!\ /!\ /!\ /!\ /!\ /!\ /!\ DISCLAIMER /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\
#
# This Makefile is only meant to be used for DEVELOPMENT purpose as we are
# changing the user id that will run in the container.
#
# PLEASE DO NOT USE IT FOR YOUR CI/PRODUCTION/WHATEVER...
#
# /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\ /!\
#
# Note to developers:
#
# While editing this file, please respect the following statements:
#
# 1. Every variable should be defined in the ad hoc VARIABLES section with a
#    relevant subsection
# 2. Every new rule should be defined in the ad hoc RULES section with a
#    relevant subsection depending on the targeted service
# 3. Rules should be sorted alphabetically within their section
# 4. When a rule has multiple dependencies, you should:
#    - duplicate the rule name to add the help string (if required)
#    - write one dependency per line to increase readability and diffs
# 5. .PHONY rule statement should be written after the corresponding rule
# ==============================================================================
# VARIABLES

BOLD  := \033[1m
RESET := \033[0m
GREEN := \033[1;32m
SHELL := /usr/bin/env bash

# -- Database

DB_HOST            = postgresql
DB_PORT            = 5432

# -- Docker
# Get the current user ID to use for docker run and docker exec commands
ifeq ($(OS),Windows_NT)
DOCKER_USER         := 0:0     # run containers as root on Windows
else
DOCKER_UID          := $(shell id -u)
DOCKER_GID          := $(shell id -g)
DOCKER_USER         := $(DOCKER_UID):$(DOCKER_GID)
endif
APP_NAME           ?= menshen
COMPOSE             = DOCKER_UID=$(DOCKER_UID) DOCKER_GID=$(DOCKER_GID) DOCKER_USER=$(DOCKER_USER) docker compose
COMPOSE_EXEC        = $(COMPOSE) exec
COMPOSE_EXEC_APP    = $(COMPOSE_EXEC) $(APP_NAME)
COMPOSE_RUN         = $(COMPOSE) run --rm
COMPOSE_RUN_APP     = $(COMPOSE_RUN) $(APP_NAME)
COMPOSE_RUN_APP_UV  = $(COMPOSE_RUN_APP) uv run

# -- Backend
MANAGE              = $(COMPOSE_RUN_APP_UV) python manage.py

# -- Client
CLIENT_UV           = cd src/client && uv
CLIENT_UV_RUN       = $(CLIENT_UV) run

# -- Development scripts
SCRIPTS_UV          = cd src/scripts && uv
SCRIPTS_UV_RUN      = $(SCRIPTS_UV) run

# -- K8S
# Containers of the kind cluster created by build-k8s-cluster, shared by the La
# Suite projects
K8S_CLUSTER_CONTAINERS = suite-control-plane kind-registry
# Tilt removes the monitoring resources only if their CRDs were ever installed
# (they are left in the cluster): without them, their kinds are unknown
K8S_TILT_DOWN_ARGS = $(if $(shell kubectl get crd servicemonitors.monitoring.coreos.com 2>/dev/null),-- --monitoring)

# -- Playground
COMPOSE_EXEC_SOURCE_UV = $(COMPOSE_EXEC) playground-source uv run
COMPOSE_EXEC_TARGET_UV = $(COMPOSE_EXEC) playground-target uv run

# ==============================================================================
# RULES

default: help

data/static:
	@mkdir -p data/static

env.d/development/common.local:
	@bin/local-env

env.d/development/kc_postgresql.local:
	@touch env.d/development/kc_postgresql.local

env.d/development/postgresql.local:
	@touch env.d/development/postgresql.local

env.d/development/proconnect.local:
	@cp env.d/development/proconnect env.d/development/proconnect.local
	@echo -e "$(BOLD)Created env.d/development/proconnect.local environment.$(RESET)"
	@echo -e "$(GREEN)It should be edited with appropriate credentials!$(RESET)"

LOCAL_ENV = \
  env.d/development/common.local \
	env.d/development/kc_postgresql.local \
	env.d/development/postgresql.local \
	env.d/development/proconnect.local

# -- Project
#
create-env-local-files: $(LOCAL_ENV)
create-env-local-files: ## create env.local files in env.d/development
.PHONY: create-env-local-files

create-docker-network: ## create the docker network shared by La Suite projects
	@docker network inspect lasuite-network > /dev/null 2>&1 || \
		docker network create lasuite-network
.PHONY: create-docker-network

pre-bootstrap: \
	data/static \
	create-env-local-files \
	create-docker-network
.PHONY: pre-bootstrap

post-bootstrap: \
	migrate \
	demo \
	back-i18n-compile
.PHONY: post-bootstrap

post-bootstrap-pc:
	APP_NAME=menshen-pc $(MAKE) migrate
	APP_NAME=menshen-pc $(MAKE) demo
.PHONY: post-bootstrap-pc

pre-beautiful-bootstrap: ## Display a welcome message before bootstrap
ifeq ($(OS),Windows_NT)
	@echo ""
	@echo "================================================================================"
	@echo ""
	@echo "  Welcome to Menshen - Token exchange authz server from La Suite!
	@echo ""
	@echo "  This will set up your development environment with:"
	@echo "  - Docker containers for all services"
	@echo "  - Database migrations and static files"
	@echo "  - Environment configuration files"
	@echo ""
	@echo "  Services will be available at:"
	@echo "  - API:      http://localhost:8071"
	@echo "  - Admin:    http://localhost:8071/admin"
	@echo ""
	@echo "================================================================================"
	@echo ""
	@echo "Starting bootstrap process..."
else
	@echo -e "$(BOLD)"
	@echo "╔══════════════════════════════════════════════════════════════════════════════╗"
	@echo "║                                                                              ║"
	@echo "║  🚀 Welcome to Menshen - Token exchange authz server from La Suite! 🚀       ║"
	@echo "║                                                                              ║"
	@echo "║  This will set up your development environment with:                         ║"
	@echo "║  • Docker containers for all services                                        ║"
	@echo "║  • Database migrations and static files                                      ║"
	@echo "║  • Environment configuration files                                           ║"
	@echo "║                                                                              ║"
	@echo "║  Services will be available at:                                              ║"
	@echo "║  • API:      http://localhost:8071                                           ║"
	@echo "║  • Admin:    http://localhost:8071/admin                                     ║"
	@echo "║                                                                              ║"
	@echo "╚══════════════════════════════════════════════════════════════════════════════╝"
	@echo -e "$(RESET)"
	@echo -e "$(GREEN)Starting bootstrap process...$(RESET)"
endif
	@echo "" 
.PHONY: pre-beautiful-bootstrap

post-beautiful-bootstrap: ## Display a success message after bootstrap
	@echo ""
ifeq ($(OS),Windows_NT)
	@echo "Bootstrap completed successfully!"
	@echo ""
	@echo "Next steps:"
	@echo "  - Play with the API at http://localhost:8071"
	@echo "  - Run 'make help' to see all available commands"
else
	@echo -e "$(GREEN)🎉 Bootstrap completed successfully!$(RESET)"
	@echo ""
	@echo -e "$(BOLD)Next steps:$(RESET)"
	@echo "  • Play with the API at http://localhost:8071"
	@echo "  • Run 'make help' to see all available commands"
endif
	@echo ""
.PHONY: post-beautiful-bootstrap

bootstrap: ## Prepare the project for local development
bootstrap: \
	pre-beautiful-bootstrap \
	pre-bootstrap \
	build \
	post-bootstrap \
	run \
	post-beautiful-bootstrap
.PHONY: bootstrap

# -- Docker/compose
#
build: cache ?=
build: ## build the project containers
	@$(COMPOSE) build $(cache)
.PHONY: build

build-backend: cache ?=
build-backend: ## build the menshen container
	@$(COMPOSE) build menshen $(cache)
.PHONY: build-backend

build-playground: \
  build-playground-source \
  build-playground-target
build-playground:  ## build playground services container
.PHONY: build-playground

build-playground-source: cache ?=
build-playground-source: ## build the playground-source container
	@$(COMPOSE) build playground-source $(cache)
.PHONY: build-playground-source

build-playground-target: cache ?=
build-playground-target: ## build the playground-target container
	@$(COMPOSE) build playground-target $(cache)
.PHONY: build-playground-target

down: ## stop and remove containers, networks, images, and volumes
	@$(COMPOSE) down
.PHONY: down

logs: ## display menshen logs (follow mode)
	@$(COMPOSE) logs -f menshen
.PHONY: logs

run-backend: ## Start only the backend application and all needed services
	@$(COMPOSE) up --force-recreate -d menshen keycloak
.PHONY: run-backend

run-playground: ## start the playground 
	$(COMPOSE) up --force-recreate -d playground-source playground-target
.PHONY: run-playground

run-playground-pc: ## start the playground (with ProConnect integration)
	$(COMPOSE) up --force-recreate -d playground-source-pc playground-target-pc
.PHONY: run-playground-pc

run: ## start the wsgi (production) and development server
run: 
	@$(MAKE) run-backend
.PHONY: run

status: ## an alias for "docker compose ps"
	@$(COMPOSE) ps
.PHONY: status

stop: ## stop the development server using Docker
	@$(COMPOSE) stop
.PHONY: stop

watch: ## watch changes in playground source code (development mode)
	@$(COMPOSE) watch playground-source playground-target
.PHONY: watch 

watch-pc: ## watch changes in playground source code (development mode with Proconnect integration)
	@$(COMPOSE) watch playground-source-pc playground-target-pc
.PHONY: watch-pc
# -- Quality checks
#
lint: ## run project linters
lint: \
  lint-back \
  lint-client \
  lint-playground \
  lint-scripts
.PHONY: lint

lint-back: ## lint back-end python sources
lint-back: \
  lint-back-ruff-format \
  lint-back-ruff-check \
  lint-back-ty-check
.PHONY: lint-back

lint-back-ruff-format: ## format back-end python sources with ruff
	@echo 'lint-back:ruff-format started…'
	@$(COMPOSE_RUN_APP_UV) ruff format .
.PHONY: lint-back-ruff-format

lint-back-ruff-check: ## lint back-end python sources with ruff
	@echo 'lint-back:ruff-check started…'
	@$(COMPOSE_RUN_APP_UV) ruff check . --fix
.PHONY: lint-back-ruff-check

lint-back-ty-check: ## lint back-end python sources with ty
	@echo 'lint-back:ty-check started…'
	@$(COMPOSE_RUN_APP_UV) ty check
.PHONY: lint-back-ty-check

lint-scripts: ## lint development scripts python sources
lint-scripts: \
  lint-scripts-ruff-format \
  lint-scripts-ruff-check \
  lint-scripts-ty-check
.PHONY: lint-scripts

lint-scripts-ruff-format: ## format development scripts python sources with ruff
	@echo 'lint-scripts:ruff-format started…'
	@$(SCRIPTS_UV_RUN) ruff format .
.PHONY: lint-scripts-ruff-format

lint-scripts-ruff-check: ## lint development scripts python sources with ruff
	@echo 'lint-scripts:ruff-check started…'
	@$(SCRIPTS_UV_RUN) ruff check . --fix
.PHONY: lint-scripts-ruff-check

lint-scripts-ty-check: ## lint development scripts python sources with ty
	@echo 'lint-scripts:ty-check started…'
	@$(SCRIPTS_UV_RUN) ty check
.PHONY: lint-scripts-ty-check

lint-client: ## lint client python sources
lint-client: \
  lint-client-ruff-format \
  lint-client-ruff-check \
  lint-client-ty-check
.PHONY: lint-client

lint-client-ruff-format: ## format client python sources with ruff
	@echo 'lint-client:ruff-format started…'
	@$(CLIENT_UV_RUN) ruff format .
.PHONY: lint-client-ruff-format

lint-client-ruff-check: ## lint client python sources with ruff
	@echo 'lint-client:ruff-check started…'
	@$(CLIENT_UV_RUN) ruff check . --fix
.PHONY: lint-client-ruff-check

lint-client-ty-check: ## lint client python sources with ty
	@echo 'lint-client:ty-check started…'
	@$(CLIENT_UV_RUN) ty check
.PHONY: lint-client-ty-check

lint-playground: ## lint playground python sources
lint-playground: \
  lint-playground-source \
  lint-playground-target
.PHONY: lint-playground

lint-playground-source: ## lint playground-source python sources
lint-playground-source: \
  lint-playground-source-ruff-format \
  lint-playground-source-ruff-check
.PHONY: lint-playground-source

lint-playground-source-ruff-check: ## lint playground-source python sources with ruff
	@echo 'lint-playground-source:ruff-check started…'
	@$(COMPOSE_EXEC_SOURCE_UV) ruff check . --fix
.PHONY: lint-playground-source-ruff-check

lint-playground-source-ruff-format: ## format playground-source python sources with ruff
	@echo 'lint-playground-source:ruff-format started…'
	@$(COMPOSE_EXEC_SOURCE_UV) ruff format .
.PHONY: lint-playground-source-ruff-format

lint-playground-target: ## lint playground-target python sources
lint-playground-target: \
  lint-playground-target-ruff-format \
  lint-playground-target-ruff-check
.PHONY: lint-playground-target

lint-playground-target-ruff-check: ## lint playground-target python sources with ruff
	@echo 'lint-playground-target:ruff-check started…'
	@$(COMPOSE_EXEC_TARGET_UV) ruff check . --fix
.PHONY: lint-playground-target-ruff-check

lint-playground-target-ruff-format: ## format playground-target python sources with ruff
	@echo 'lint-playground-target:ruff-format started…'
	@$(COMPOSE_EXEC_TARGET_UV) ruff format .
.PHONY: lint-playground-target-ruff-format

test: ## run project tests
test: \
  test-back \
  test-client \
  test-scripts
.PHONY: test

test-back: ## run back-end tests
	bin/pytest
.PHONY: test-back

test-back-parallel: ## run all back-end tests in parallel
	bin/pytest -n auto
.PHONY: test-back-parallel

test-scripts: ## run development scripts tests
	$(SCRIPTS_UV_RUN) pytest
.PHONY: test-scripts

test-client: ## run client tests 
	$(CLIENT_UV_RUN) pytest
.PHONY: test-client

test-e2e: ## run e2e tests
	$(MAKE) stop
	# Remove containers so that we reset their state
	$(COMPOSE) down playground-source-e2e playground-target-e2e
	$(COMPOSE_RUN) playwright
.PHONY: test-e2e

test-playground: ## run playground tests
	# You should run the watcher first or rebuild the container
	@$(COMPOSE_EXEC_TARGET_UV) pytest
.PHONY: test-playground

# -- Backend
#
demo: ## flush db then create a demo for load testing purpose
	@$(MAKE) resetdb
	@$(MANAGE) create_demo
.PHONY: demo

makemigrations:  ## run django makemigrations for the menshen project.
	@echo -e "$(BOLD)Running makemigrations$(RESET)"
	@$(COMPOSE) up -d postgresql
	@$(MANAGE) makemigrations
.PHONY: makemigrations

migrate:  ## run django migrations for the menshen project.
	@echo -e "$(BOLD)Running migrations$(RESET)"
	@$(MANAGE) migrate
.PHONY: migrate

superuser: ## Create an admin superuser with password "admin"
	@echo -e "$(BOLD)Creating a Django superuser$(RESET)"
	$(MANAGE) createsuperuser --no-input
.PHONY: superuser

back-i18n-compile: ## compile the gettext files
	@$(MANAGE) compilemessages
.PHONY: back-i18n-compile

back-i18n-generate: ## create the .pot files used for i18n
	@$(MANAGE) makemessages -a --keep-pot --all
.PHONY: back-i18n-generate

shell: ## connect to database shell
	@$(MANAGE) shell #_plus
.PHONY: dbshell

# -- Database
#
dbshell: ## connect to database shell
	docker compose exec menshen python manage.py dbshell
.PHONY: dbshell

resetdb: ## flush database and create a superuser "admin"
	@echo -e "$(BOLD)Flush database$(RESET)"
	@$(MANAGE) flush --no-input
	@${MAKE} superuser
.PHONY: resetdb

# -- K8S
#
build-k8s-cluster: ## build the kubernetes cluster using kind
	curl \
		https://raw.githubusercontent.com/numerique-gouv/tools/refs/heads/main/kind/create_cluster.sh | \
		bash -s -- menshen
.PHONY: build-k8s-cluster

k8s-dev: ## start developing locally using Tilt
	tilt up
.PHONY: k8s-dev

k8s-dev-monitoring: ## start developing locally using Tilt, with Prometheus and Grafana
	tilt up -- --monitoring
.PHONY: k8s-dev-monitoring

k8s-dev-seed-metrics: ## generate traffic on the local cluster to feed the monitoring dashboard
	$(SCRIPTS_UV_RUN) python seed_metrics.py $(ARGS)
.PHONY: k8s-dev-seed-metrics

k8s-start: ## start the stopped local kubernetes cluster (then run make k8s-dev)
	docker start $(K8S_CLUSTER_CONTAINERS)
.PHONY: k8s-start

k8s-stop: ## remove the Tilt resources and stop the local kubernetes cluster (quit Tilt first)
	-tilt down $(K8S_TILT_DOWN_ARGS)
	docker stop $(K8S_CLUSTER_CONTAINERS)
.PHONY: k8s-stop

# -- Misc
clean: ## restore repository state as it was freshly cloned
	git clean -idx
.PHONY: clean

help:
	@echo -e "$(BOLD)Menshen Makefile$(RESET)\n"
	@echo -e "Please use 'make $(BOLD)target$(RESET)' where $(BOLD)target$(RESET) is one of:\n"
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(firstword $(MAKEFILE_LIST)) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "$(GREEN)%-30s$(RESET) %s\n", $$1, $$2}'
.PHONY: help
