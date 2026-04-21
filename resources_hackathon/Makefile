install:
	uv sync
	#uv run pre-commit install

lint:
	uv run pre-commit run --all

run_adk:
	uv run adk web

share_zipped_starter:
	mv README.md README.md.bak; \
	cp README_customer_facing.md README.md; \
	zip -r hackathon_starter.zip . -x@zip.ignore; \
	mv README.md.bak README.md

agent_descriptions:
  # npm needs to be installed globally + pnpm install md-to-pdf, puppeteer
	@echo "Merging READMEs and generating PDF..."
	cat agent*/README.md > agent_descriptions.md
	pnpm md-to-pdf agent_descriptions.md
	@echo "agent_descriptions.pdf generated successfully."

# --- Commands from Agent Starter Pack ---

backend: deploy

deploy:
	# Export dependencies to requirements file using uv export.
	(uv export --no-hashes --no-header --no-dev --no-emit-project --no-annotate > agent05_youtube_highlights_agent/app_utils/.requirements.txt 2>/dev/null || \
	uv export --no-hashes --no-header --no-dev --no-emit-project > agent05_youtube_highlights_agent/app_utils/.requirements.txt) && \
	uv run -m agent05_youtube_highlights_agent.app_utils.deploy \
		--source-packages=./agent05_youtube_highlights_agent \
		--entrypoint-module=agent05_youtube_highlights_agent.agent_engine_app \
		--entrypoint-object=agent_engine \
		--requirements-file=agent05_youtube_highlights_agent/app_utils/.requirements.txt \
		$(if $(AGENT_IDENTITY),--agent-identity) \
		$(if $(filter command line,$(origin SECRETS)),--set-secrets="$(SECRETS)")

eval:
	@echo "==============================================================================="
	@echo "| Running Agent Evaluation                                                    |"
	@echo "==============================================================================="
	uv sync --dev --extra eval
	uv run adk eval ./agent05_youtube_highlights_agent $${EVALSET:-tests/eval/evalsets/basic.evalset.json} \
		$(if $(EVAL_CONFIG),--config_file_path=$(EVAL_CONFIG),$(if $(wildcard tests/eval/eval_config.json),--config_file_path=tests/eval/eval_config.json,))

eval-all:
	@echo "==============================================================================="
	@echo "| Running All Evalsets                                                        |"
	@echo "==============================================================================="
	@for evalset in tests/eval/evalsets/*.evalset.json; do \
		echo ""; \
		echo "▶ Running: $$evalset"; \
		$(MAKE) eval EVALSET=$$evalset || exit 1; \
	done
	@echo ""
	@echo "✅ All evalsets completed"

playground:
	@echo "==============================================================================="
	@echo "| 🚀 Starting your agent playground...                                        |"
	@echo "|                                                                             |"
	@echo "| 💡 Try asking: What's the weather in San Francisco?                         |"
	@echo "|                                                                             |"
	@echo "| 🔍 IMPORTANT: Select the 'agent05_youtube_highlights_agent' folder to interact with your agent.          |"
	@echo "==============================================================================="
	uv run adk web . --port 8501 --reload_agents

register-gemini-enterprise:
	@uvx agent-starter-pack@0.41.1 register-gemini-enterprise

setup-dev-env:
	PROJECT_ID=$$(gcloud config get-value project) && \
	(cd deployment/terraform/dev && terraform init && terraform apply --var-file vars/env.tfvars --var dev_project_id=$$PROJECT_ID --auto-approve)

test:
	uv sync --dev
	uv run pytest tests/unit && uv run pytest tests/integration

