#!/bin/bash
# prepare-kernel.sh - Set up the Linux kernel tree for building
# nand_partitions.ko against the Meraki MR33 diagnostic firmware kernel.
#
# This clones riptidewave93/meraki-linux at the appropriate tag, drops the
# device's /proc/config.gz in as the .config (you provide it), tweaks a
# few configs that need to differ from the device's reported config in
# order to produce binary-compatible modules, and runs modules_prepare.
#
# Run from the top of this repo. After it succeeds you can run `make`.
#
# Required: a copy of the device's /proc/config.gz (or equivalent) at
#   ./device-config.gz
# Pull it from the device with:
#   ssh root@<mr33> 'cat /proc/config.gz' > device-config.gz
# (or scp/tftp/whatever; the file just has to be at that path).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
KDIR="$REPO_DIR/linux-3.14.43"
TOOLCHAIN_DIR="$REPO_DIR/gcc-linaro-arm-linux-gnueabihf-4.8-2014.01_linux"
KERNEL_REPO="https://github.com/riptidewave93/meraki-linux.git"
KERNEL_BRANCH="r25-linux-3.14-20170427"
TOOLCHAIN_URL="https://releases.linaro.org/14.01/components/toolchain/binaries/gcc-linaro-arm-linux-gnueabihf-4.8-2014.01_linux.tar.xz"

CONFIG_GZ="$REPO_DIR/device-config.gz"

echo "=== nand_partitions kernel preparation ==="

# 1) Toolchain
if [ ! -x "$TOOLCHAIN_DIR/bin/arm-linux-gnueabihf-gcc" ]; then
    echo "==> Fetching Linaro 4.8 toolchain..."
    cd "$REPO_DIR"
    if [ ! -f gcc-linaro-arm-linux-gnueabihf-4.8-2014.01_linux.tar.xz ]; then
        wget -q --show-progress "$TOOLCHAIN_URL"
    fi
    tar -xf gcc-linaro-arm-linux-gnueabihf-4.8-2014.01_linux.tar.xz
fi

# 2) Kernel source
if [ ! -d "$KDIR" ]; then
    echo "==> Cloning Meraki kernel source..."
    cd "$REPO_DIR"
    git clone --depth=1 --branch "$KERNEL_BRANCH" "$KERNEL_REPO" linux-3.14.43-src
    ln -sfn linux-3.14.43-src "$KDIR"
fi

# 3) Device config
if [ ! -f "$CONFIG_GZ" ]; then
    echo "ERROR: device-config.gz not found." >&2
    echo "Pull /proc/config.gz from the running device and place it at:" >&2
    echo "  $CONFIG_GZ" >&2
    exit 1
fi

echo "==> Installing .config from $CONFIG_GZ"
zcat "$CONFIG_GZ" > "$KDIR/.config"

# 4) Tweaks that need to differ from the device's reported config
echo "==> Applying required config tweaks"

# CONFIG_CONSTRUCTORS=y: gives sizeof(struct module) = 344 bytes, matching
# the running kernel. (The graft step also fixes this, but matching the
# size makes the graft cleaner and avoids depending on lucky alignment.)
if grep -q '^# CONFIG_CONSTRUCTORS is not set' "$KDIR/.config"; then
    sed -i 's|^# CONFIG_CONSTRUCTORS is not set|CONFIG_CONSTRUCTORS=y|' "$KDIR/.config"
elif ! grep -q '^CONFIG_CONSTRUCTORS=y' "$KDIR/.config"; then
    echo 'CONFIG_CONSTRUCTORS=y' >> "$KDIR/.config"
fi

# CONFIG_DEBUG_INFO off: makes the .ko much smaller (~30KB → ~3KB) and
# closer in shape to the donor. Not strictly required for the graft to
# work, but reduces noise.
sed -i 's|^CONFIG_DEBUG_INFO=y|# CONFIG_DEBUG_INFO is not set|' "$KDIR/.config"

# 5) Match the device's SUBLEVEL (the Meraki tarball is actually 3.14.79
# upstream but the Meraki kernel is sublevel 43, and modpost embeds this
# as part of vermagic which the loader compares).
sed -i 's/^SUBLEVEL = .*/SUBLEVEL = 43/' "$KDIR/Makefile"

# Suppress "+" suffix on kernel version that comes from missing scmversion.
touch "$KDIR/.scmversion"

# 6) Reconcile config and prepare for module builds.
echo "==> Running olddefconfig + modules_prepare"
export PATH="$TOOLCHAIN_DIR/bin:$PATH"
make -C "$KDIR" \
    ARCH=arm \
    CROSS_COMPILE=arm-linux-gnueabihf- \
    HOSTCFLAGS="-fcommon" \
    olddefconfig

# Verify the tweaks actually took effect (olddefconfig can drop options
# whose Kconfig dependencies aren't met).
if ! grep -q '^CONFIG_CONSTRUCTORS=y' "$KDIR/.config"; then
    echo "WARNING: CONFIG_CONSTRUCTORS got dropped during olddefconfig." >&2
    echo "         The graft may still work, but struct module size will be 336 not 344." >&2
fi

make -C "$KDIR" \
    ARCH=arm \
    CROSS_COMPILE=arm-linux-gnueabihf- \
    HOSTCFLAGS="-fcommon" \
    modules_prepare

echo "==> Kernel prepared."
echo "Now run: make"
