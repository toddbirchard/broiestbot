PROJECT_NAME := $(shell basename $CURDIR)
VIRTUAL_ENVIRONMENT := $(CURDIR)/.venv
LOCAL_PYTHON := $(VIRTUAL_ENVIRONMENT)/bin/python

define HELP
Manage $(PROJECT_NAME). Usage:

make run        - Run $(PROJECT_NAME) locally.
make install    - Create local virtualenv & install dependencies.
make kill       - Kill running instance of the bot.
make deploy     - Set up project & run locally.
make update     - Update dependencies via Poetry and output resulting `requirements.txt`.
make format     - Run Python code formatter & sort dependencies.
make lint       - Check code with flake8.
make test       - Run unit tests and build coverage reports.
make integration - Run disposable MySQL tests using TEST_MYSQL_URI.
make clean      - Remove extraneous compiled files, caches, logs, etc.

endef
export HELP

.PHONY: run install deploy update format lint clean help


all help:
	@echo "$$HELP"

env: $(VIRTUAL_ENVIRONMENT)

$(VIRTUAL_ENVIRONMENT):
	if [ ! -d $(VIRTUAL_ENVIRONMENT) ]; then \
		echo "Creating Python virtual environment..."; \
		python3 -m venv $(VIRTUAL_ENVIRONMENT); \
	fi

.PHONY: run
run: env
	@echo $$$$ > $(CURDIR)/broiestbot.pid; exec $(LOCAL_PYTHON) -m uvicorn asgi:app --uds $(CURDIR)/broiestbot.sock --lifespan on --workers 1

.PHONY: install
install: env
	$(LOCAL_PYTHON) -m pip install --upgrade pip setuptools wheel && \
	$(LOCAL_PYTHON) -m pip install -r requirements.txt && \
	echo "Installed dependencies in virtualenv \`${VIRTUAL_ENVIRONMENT}\`";

.PHONY: kill
kill:
	@pid=$$(cat "$(CURDIR)/broiestbot.pid" 2>/dev/null) || exit 0; \
	case "$$pid" in ""|*[!0-9]*) exit 1;; esac; \
	if ps -p "$$pid" -o command= | grep -Fq -- "uvicorn asgi:app --uds $(CURDIR)/broiestbot.sock"; then \
		kill "$$pid" && rm -f "$(CURDIR)/broiestbot.pid"; \
	fi

.PHONY: integration
integration: env
	$(LOCAL_PYTHON) -m pytest tests/test_database.py --mysql -v

.PHONY: deploy
deploy:
	$(MAKE) install
	$(MAKE) run

.PHONY: test
test: env
	$(LOCAL_PYTHON) -m \
		coverage run -m pytest broiestbot clients -v \
		--disable-warnings && \
		$(LOCAL_PYTHON) -m coverage html --title='Coverage Report' -d .reports

.PHONY: update
update: env
	$(LOCAL_PYTHON) -m pip install --upgrade pip setuptools wheel && \
	poetry update && \
	poetry export -f requirements.txt --output requirements.txt --without-hashes && \
	echo "Updated dependencies in virtualenv \`${VIRTUAL_ENVIRONMENT}\`";

.PHONY: format
format: env
	$(LOCAL_PYTHON) -m isort .
	$(LOCAL_PYTHON) -m black .

.PHONY: lint
lint: env
	$(LOCAL_PYTHON) -m flake8 . --count \
			--select=E9,F63,F7,F82 \
			--exclude .git,.github,__pycache__,.pytest_cache,.venv,logs,creds,.venv,docs,logs,.reports \
			--show-source \
			--statistics

.PHONY: clean
clean:
	find . -name '.coverage' -delete && \
	find . -wholename '**/*.pyc' -delete && \
	find . -wholename '**/logs/*.json' -exec rm -rf {} + && \
	find . -wholename '**/logs/*.log' -exec rm -rf {} + && \
	find . -type d -wholename '__pycache__' -exec rm -rf {} + && \
	find . -type d -wholename '.venv' -exec rm -rf {} + && \
	find . -type d -wholename '.pytest_cache' -exec rm -rf {} + && \
	find . -type d -wholename '**/.pytest_cache' -exec rm -rf {} + && \
	find . -type d -wholename './.reports/*' -exec rm -rf {} +