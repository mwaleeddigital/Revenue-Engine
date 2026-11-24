.PHONY: install demo test run dashboard serve status reset

install:
	pip install -r requirements.txt

demo:            ## generate data, seed CRM history, run pipeline, render dashboard (mock mode)
	python -m revenue_engine.cli demo

run:             ## process the sample lead file with whatever integrations have keys
	python -m revenue_engine.cli run --csv data/sample_leads.csv

dashboard:
	python -m revenue_engine.cli dashboard

serve:           ## inbound lead webhook on :8000
	uvicorn revenue_engine.webhook:app --reload

status:
	python -m revenue_engine.cli status

test:
	python -m pytest -q

reset:
	python -m revenue_engine.cli reset
