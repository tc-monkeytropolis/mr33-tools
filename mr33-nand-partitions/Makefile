# Build for nand_partitions.ko on the Meraki MR33 diagnostic firmware.
#
# This Makefile does two passes:
#
#   1. Standard kbuild: compiles nand_partitions.c, generates a .ko.
#   2. Binary graft: splices a known-good .gnu.linkonce.this_module
#      section (and matching relocation entries) from a donor module
#      pulled off the device. Without this graft, the resulting .ko
#      crashes the kernel module loader on insmod. See README.md for
#      the gory details.
#
# Override on the command line if needed:
#   make KDIR=/path/to/kernel CROSS_COMPILE=/path/to/cross- ARCH=arm
#
# The defaults assume the layout described in README.md:
#   ./
#     Makefile (this file)
#     nand_partitions.c
#     graft_this_module.py
#     donor/md5.ko
#     gcc-linaro-arm-linux-gnueabihf-4.8-2014.01_linux/   (toolchain)
#     linux-3.14.43/                                       (prepared kernel)

obj-m += nand_partitions.o

PWD  := $(shell pwd)
ARCH ?= arm
CROSS_COMPILE ?= $(PWD)/gcc-linaro-arm-linux-gnueabihf-4.8-2014.01_linux/bin/arm-linux-gnueabihf-
KDIR ?= $(PWD)/linux-3.14.43
DONOR ?= $(PWD)/donor/md5.ko
MODNAME ?= nand_partitions

MAKE_ARGS := ARCH=$(ARCH) CROSS_COMPILE=$(CROSS_COMPILE)

.PHONY: all clean info check

all: nand_partitions_grafted.ko

nand_partitions.ko:
	$(MAKE) -C $(KDIR) M=$(PWD) $(MAKE_ARGS) modules

nand_partitions_grafted.ko: nand_partitions.ko $(DONOR) graft_this_module.py
	@echo ">>> Grafting donor __this_module section..."
	python3 graft_this_module.py $(DONOR) nand_partitions.ko $(MODNAME) $@
	@echo ">>> Built $@"
	@$(CROSS_COMPILE)readelf -h $@ > /dev/null && echo "    ELF OK"
	@strings $@ | grep ^vermagic= | sed 's/^/    /'

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) $(MAKE_ARGS) clean
	rm -f nand_partitions_grafted.ko

# Sanity-check the build environment.
check:
	@test -x $(CROSS_COMPILE)gcc || { echo "ERROR: cross toolchain not found at $(CROSS_COMPILE)gcc"; exit 1; }
	@test -f $(KDIR)/Makefile || { echo "ERROR: kernel tree not found at $(KDIR)"; exit 1; }
	@test -f $(KDIR)/.config || { echo "ERROR: kernel tree not configured (no .config)"; exit 1; }
	@test -f $(KDIR)/include/generated/autoconf.h || { echo "ERROR: kernel not prepared (run prepare-kernel.sh)"; exit 1; }
	@test -f $(DONOR) || { echo "ERROR: donor module not found at $(DONOR)"; exit 1; }
	@grep -q '^CONFIG_CONSTRUCTORS=y' $(KDIR)/.config || echo "WARNING: CONFIG_CONSTRUCTORS not =y; struct module size may not match device"
	@echo "build environment OK"

info:
	@echo "ARCH          = $(ARCH)"
	@echo "CROSS_COMPILE = $(CROSS_COMPILE)"
	@echo "KDIR          = $(KDIR)"
	@echo "DONOR         = $(DONOR)"
	@echo "MODNAME       = $(MODNAME)"
