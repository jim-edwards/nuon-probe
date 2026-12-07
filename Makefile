# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
#
#   make disc    build build/NUON.CD (to burn) and build/nuance/NUON.CD (with the
#                emulator-only tests) with the VM Labs SDK
#   make check   run the host tests (some run the disc in Nuance)
#   make smoke   run the disc in Nuance and keep a screenshot in build/smoke

PYTHON ?= python3
NUANCE_DIR ?= $(HOME)/NuanceResurrection

.PHONY: all disc check smoke clean

all: disc

disc:
	$(MAKE) -C probe
	$(MAKE) -C probe B=../build/nuance NUANCE=1

check:
	PYTHONPATH=host $(PYTHON) -m unittest discover -s host/tests -t host

smoke: disc
	mkdir -p build/smoke
	$(NUANCE_DIR)/build-testing/nuance-cli --frames 300 --shot-every 300 \
		--out build/smoke --timeout 120 build/NUON.CD

clean:
	rm -rf build
