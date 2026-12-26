MODULE_TOPDIR = ../..

PGM = i.rsprep.suite

# Shared libraries and controlled sensor presets shipped with this add-on.
LIBS = physac_core.py rsprep_auto.py rsprep_core.py \
	rsprep_crs.py rsprep_fusion.py rsprep_sources.py
PRESETS = $(wildcard config/*.json)

INST_DIR ?= $(GISBASE)

include $(MODULE_TOPDIR)/include/Make/Script.make

default: script

# Script.make installs the entry script and the manual only. This add-on also
# needs its six internal libraries next to the entry script and its 50 sensor
# presets under $(ETC)/$(PGM)/config.
install: install-rsprep-files

.PHONY: install-rsprep-files

install-rsprep-files:
	$(MKDIR) $(DESTDIR)$(INST_DIR)/scripts
	$(INSTALL_DATA) $(LIBS) $(DESTDIR)$(INST_DIR)/scripts/
	$(MKDIR) $(DESTDIR)$(INST_DIR)/etc/$(PGM)/config
	$(INSTALL_DATA) $(PRESETS) $(DESTDIR)$(INST_DIR)/etc/$(PGM)/config/
