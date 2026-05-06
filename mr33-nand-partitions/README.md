# nand_partitions for Meraki MR33 diagnostic firmware

A kernel module that registers the missing MTD partitions on a Meraki MR33
running its diagnostic firmware. The diagnostic firmware's device tree only
exposes the ART partition; the rest of the NAND is invisible to userspace.
This module reaches the master MTD via the back door and registers the
remaining partitions at runtime, which is enough to attach UBI and read
the rest of the device's flash.

## Result

Before:

```
$ cat /proc/mtd
dev:    size   erasesize  name
mtd0: 00080000 00020000 "0:ART"
```

After `insmod nand_partitions_grafted.ko`:

```
$ cat /proc/mtd
dev:    size   erasesize  name
mtd0: 00080000 00020000 "0:ART"
mtd1: 00100000 00020000 "sbl1"
mtd2: 00100000 00020000 "mibib"
mtd3: 00100000 00020000 "bootconfig"
mtd4: 00100000 00020000 "qsee"
mtd5: 00100000 00020000 "qsee_alt"
mtd6: 00080000 00020000 "cdt"
mtd7: 00080000 00020000 "cdt_alt"
mtd8: 00080000 00020000 "ddrparams"
mtd9: 00200000 00020000 "u-boot"
mtd10: 07000000 00020000 "ubi"
```

You can then `ubiattach` the ubi partition and mount its volumes:

```
ubiattach -m 10
mkdir /mnt/storage
mount -t ubifs ubi0:storage /mnt/storage
```

## Hardware / firmware compatibility

This module was developed and tested against:

- Meraki MR33 (Qualcomm IPQ40xx)
- Diagnostic firmware, kernel `Linux 3.14.43 SMP PREEMPT` built
  Wed Nov 30 16:36:20 CST 2016 by `root@louis-linux`
- Master MTD `7980000.qcom,nand`, 128 MB, 128 KB erase blocks
- ART partition at offset 0xb00000, size 0x80000

It will probably not work unmodified on other devices or other Meraki
firmware revisions. The two pieces most likely to need adjusting:

1. The partition table (`part_names[]`, `part_offsets[]`, `part_sizes[]`
   in `nand_partitions.c`)
2. The `struct mtd_part_compat` definition - if the kernel was built with
   a different `struct mtd_info` layout than 3.14 vanilla, reading
   `mp->master` will pick up garbage and cause a crash on `insmod`

## Building

You need:

- A POSIX-ish dev environment (Linux, WSL2 — anywhere `bash` and Python 3
  run and you can install build-essential)
- The device's `/proc/config.gz`
- A donor kernel module from the device, used for binary grafting (see
  "Why the graft?" below)

### One-time setup

1. Pull `/proc/config.gz` from the running device and save it as
   `device-config.gz` in this repo:

   ```
   # On the device, dump it to where your tftp server can grab it.
   # Or use scp, or any other transfer method.
   ```

2. Run the kernel preparation script:

   ```
   ./prepare-kernel.sh
   ```

   This downloads the Linaro 4.8 cross-toolchain and the Meraki kernel
   source from `riptidewave93/meraki-linux` (branch
   `r25-linux-3.14-20170427`), drops your `device-config.gz` in,
   tweaks `CONFIG_CONSTRUCTORS=y` and `CONFIG_DEBUG_INFO=n`, fixes
   `SUBLEVEL = 43`, and runs `modules_prepare`.

3. The donor module (`donor/md5.ko`) is checked into this repo. If you're
   targeting different firmware that has a different kernel/struct-module
   layout, replace it with a matching `.ko` from your target device's
   `/lib/modules/<kver>/` directory:

   ```
   # On device:
   cat /lib/modules/3.14.43/md5.ko > /tmp/donor.ko
   # ... transfer to host ...
   cp /tmp/donor.ko donor/md5.ko
   ```

   Any small leaf module from the device should work as a donor.

### Build

```
make
```

This produces `nand_partitions_grafted.ko`. The unparented
`nand_partitions.ko` produced by the kbuild step is an intermediate
artifact — don't try to load it on the device, it'll crash the kernel.

## Installing on the device

Transfer `nand_partitions_grafted.ko` to the running device by whatever
means works (tftp, scp, etc.) and:

```
insmod /tmp/nand_partitions_grafted.ko
```

You should see something like:

```
nand_partitions: found master '7980000.qcom,nand' size 0x8000000
0x000000000000-0x000000100000 : "sbl1"
0x000000100000-0x000000200000 : "mibib"
... (etc) ...
nand_partitions: registered 10 partitions
```

The diagnostic firmware doesn't appear to have a persistent way to load
modules at boot, so you'll need to insmod each time you enter diagnostic
mode.

## Why the graft?

The short version: kbuild produces a `.ko` whose `__this_module`
relocation entries don't match the layout the running kernel expects, and
the kernel module loader crashes on `insmod` regardless of what code the
module contains. We work around it by binary-substituting a known-good
section + matching relocation entries from a donor module that we know
loads.

The longer version, for the next person who has to debug this:

The Meraki kernel was built with a vendor patch that added 8 bytes
somewhere in `struct module` — most likely between the `MODULE_UNLOAD`
fields (source_list / target_list / exit / refptr) and the next group.
Whatever the patch was, it shifted the offset of `__this_module->exit`
forward by 8 bytes relative to the upstream-3.14 layout the
`riptidewave93/meraki-linux` source tree describes.

When kbuild generates `__this_module`'s relocation entries (in
`.rel.gnu.linkonce.this_module`), the offsets it emits are based on the
`struct module` definition our headers describe — the upstream layout.
But the kernel's loader, which actually applies the relocations, walks
the in-memory struct using its OWN definition. Mismatch.

Specifically: the loader iterates the linked list at `__this_module->modules`
or similar, reading what should be a `struct list_head { next, prev }`.
But because our relocations placed `init`/`exit` 8 bytes earlier than
expected, the loader reads the wrong field, treating an unrelocated zero
or stack noise as a kernel pointer, and faults trying to dereference it.
The crash always lands at `load_module+0x1588` with a faulting address
in the `0x7f93XXXX` range, which is where addresses-without-relocation
naturally end up.

The fix is to take a `.ko` we know loads — any small stock module from
the device's `/lib/modules/3.14.43/` — and copy its `__this_module`
section content (mostly zeros, plus our module name patched in) and its
relocation entries (with the donor's offsets, but symbol indices
remapped to point to OUR `init_module`/`cleanup_module`) into our build's
output. This is what `graft_this_module.py` does. The donor's relocation
offsets are correct by definition — the kernel accepts the donor module,
so its `__this_module` relocs land where the kernel expects them to.

## Why all this?

Same reason anyone does anything with a Meraki: because someone hands
you a brick that used to be theirs and you want to see what's on it.

## Files

```
.
├── Makefile                 - build orchestration
├── README.md                - this
├── nand_partitions.c        - the module source
├── graft_this_module.py     - binary surgery to fix __this_module relocs
├── prepare-kernel.sh        - one-time kernel tree setup
└── donor/
    └── md5.ko               - donor module from device's /lib/modules
```

## License

GPL-2.0 (matches the SPDX header in the source). The donor module is also
GPL by virtue of being a Linux kernel module.
