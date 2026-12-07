PYTHON ?= python3
PLUGIN_DIR ?= $(HOME)/.gemini/config/plugins/cc-compat

.PHONY: test lint format install-plugin

test:
	PYTHONPATH=src $(PYTHON) -m pytest -v

lint:
	ruff check src tests

format:
	ruff format src tests

install-plugin:
	mkdir -p "$(PLUGIN_DIR)"
	rm -rf "$(PLUGIN_DIR)/assets" "$(PLUGIN_DIR)/rules" "$(PLUGIN_DIR)/skills" "$(PLUGIN_DIR)/scripts" "$(PLUGIN_DIR)/src"
	cp plugin.json hooks.json README.md "$(PLUGIN_DIR)/"
	cp -R assets rules skills scripts src "$(PLUGIN_DIR)/"
	find "$(PLUGIN_DIR)" -type d -name "__pycache__" -prune -exec rm -rf {} +
	find "$(PLUGIN_DIR)" -type f -name "*.pyc" -delete
	chmod +x "$(PLUGIN_DIR)/scripts/claude_compat.py"
