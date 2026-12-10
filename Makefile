.PHONY: install lint test fixture report check hub backtest-dev backtest-holdout

install:
	pip install -r requirements.txt && pip install --no-deps -e .

lint:
	ruff check src tests

test:
	pytest

fixture:  ## the whole weekly cycle offline on the test fixtures (~20 s)
	flutrack fixture-run

report:   ## rewrite the README results block from results/
	flutrack report

check: lint test fixture  ## what CI runs
	flutrack report --check

hub:      ## shallow, sparse copy of the FluSight hub for the backtest (~400 MB)
	git clone --depth 1 --filter=blob:none --sparse https://github.com/cdcepi/FluSight-forecast-hub hub
	git -C hub sparse-checkout set target-data model-output/FluSight-ensemble model-output/FluSight-baseline

backtest-dev: hub
	flutrack backtest --stage dev --hub hub

backtest-holdout: hub
	flutrack backtest --stage holdout --hub hub
