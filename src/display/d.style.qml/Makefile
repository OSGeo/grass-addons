MODULE_TOPDIR = ../..

PGM = d.style.qml

include $(MODULE_TOPDIR)/include/Make/Script.make

script: $(SCRIPTDIR)/d_style_core.py

default: script

install: script
	$(INSTALL) d_style_core.py $(INST_DIR)/scripts/
