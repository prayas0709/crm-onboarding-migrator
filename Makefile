.PHONY: install test demo data
install: ; pip install -r requirements.txt
test:    ; python -m pytest -q
demo:    ; ./scripts/demo.sh
data:    ; python data/generate_legacy.py
