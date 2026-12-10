PYTHON ?= python
DATASET ?= all
FORCE ?=

.PHONY: download-data verify-data verify-slugs

download-data:
	$(PYTHON) scripts/download_data.py --dataset $(DATASET) $(if $(FORCE),--force,)

verify-data:
	$(PYTHON) scripts/verify_data.py --dataset $(DATASET)

verify-slugs:
	$(PYTHON) scripts/download_data.py --verify-slugs --dataset $(DATASET)
