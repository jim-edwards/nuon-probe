# Copyright (c) 2026 Jim Edwards. BSD-3-Clause, see LICENSE.
#
# Builds the probe disc with the VM Labs SDK. Outputs go to ../build.

SDK ?= $(HOME)/nuance-playtest/sdk/nuon-sdk

export NUONSDK := $(SDK)
export VMLABS := $(SDK)/vmlabs
export VMBLESSDIR := $(SDK)/bless
export VMHOSTARCH := i386
export BUILDHOST := LINUX
export PATH := $(PATH):$(SDK)/bin/linux:$(VMLABS)/bin/linux

include $(VMLABS)/util/nuon_build_tools.mk

# B is the output directory. NUANCE=1 adds the nuance_only tests, for runs
# in the emulator; the burned disc is built without them.
B ?= ../build
NUANCE ?= 0
O := $(B)/obj
SUITE_FLAGS := $(if $(filter 1,$(NUANCE)),--nuance,)

# NUON.CD may not exceed 4.5 MB.
NUON_CD_LIMIT := 4718592

CFLAGS = -O2 -g -mreopt -Wall
LIBS = -lmml2d -lmutil

PYTHON ?= python3

OBJ := $(O)/main.o $(O)/frame.o $(O)/out_audio.o $(O)/audio_isr.o $(O)/screen.o \
	$(O)/tests_self.o $(O)/mpe.o $(O)/suite_table.o \
	$(patsubst asm/%.s,$(O)/%.o,$(wildcard asm/*.s))

.PHONY: all
all: $(B)/NUON.CD

$(B)/NUON.CD: $(B)/cd_app.cof
	cd $(B) && rm -f NUON.CD && CreateNuonCD
	@size=$$(stat -c %s $@); \
	if [ $$size -gt $(NUON_CD_LIMIT) ]; then \
		echo "NUON.CD is $$size bytes, over the $(NUON_CD_LIMIT) byte limit"; \
		rm -f $@; exit 1; \
	fi

$(B)/cd_app.cof: $(B)/probe.cof
	vmstrip -F -o $(B)/probe.stripped.cof $<
	coffpack -o $@ $(B)/probe.stripped.cof

$(B)/probe.cof: $(OBJ)
	$(CC) -o $@ $(OBJ) $(LIBS)

$(O)/%.o: src/%.c src/*.h | $(O)
	$(CC) $(CFLAGS) -c $< -o $@

$(O)/%.o: src/%.s | $(O)
	$(AS) -o $@ $<

$(O)/%.o: asm/%.s asm/*.i | $(O)
	$(AS) -I asm -o $@ $<

$(B)/suite_table.s $(B)/suite.json: ../suite/*.toml ../host/nuonprobe/suite.py Makefile | $(O)
	PYTHONPATH=../host $(PYTHON) -m nuonprobe.suite ../suite $(B)/suite_table.s $(B)/suite.json $(SUITE_FLAGS)

$(O)/suite_table.o: $(B)/suite_table.s | $(O)
	$(AS) -o $@ $<

$(O):
	mkdir -p $@
