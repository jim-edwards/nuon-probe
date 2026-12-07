# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
#
#   make disc    build build/probe.cof and build/NUON.CD with the VM Labs SDK
#   make check   run the host tests (some run the disc in Nuance)
#   make smoke   run the disc in Nuance and keep a screenshot in build/smoke

PYTHON ?= python3
NUANCE_DIR ?= $(HOME)/NuanceResurrection

.PHONY: all disc check smoke clean

all: disc

disc:
	$(MAKE) -C probe

check:
	PYTHONPATH=host $(PYTHON) -m unittest discover -s host/tests -t host

smoke: disc
	mkdir -p build/smoke
	$(NUANCE_DIR)/build-testing/nuance-cli --frames 300 --shot-every 300 \
		--out build/smoke --timeout 120 build/probe.cof

clean:
	rm -rf build
