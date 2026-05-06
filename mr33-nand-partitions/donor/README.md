# Donor module

Place a `md5.ko` here that you've pulled from the device's
`/lib/modules/3.14.43/md5.ko`.

## Why this directory exists

The build's binary-graft step needs a known-good `.ko` to copy
`__this_module` content and relocations from. Any small leaf module from
the device works, but `md5.ko` is the easiest — it's already loaded on
typical Meraki firmware, has no exotic dependencies, and is small.

If you replace this with a different donor, also update the `DONOR`
variable in the top-level `Makefile` (or override on the command line:
`make DONOR=donor/something_else.ko`).

## How to fetch

From a running diagnostic-mode device (assuming you have shell access):

```sh
# On device, send to your tftpd:
cd /tmp
cp /lib/modules/3.14.43/md5.ko .
tftp -l md5.ko -p 192.168.1.123  # or however you transfer
```

Or copy via scp / serial / whatever works. The file is around 5 KB.

## Compatibility

The donor must come from a kernel built with the same vendor patches as
the target device. If your Meraki firmware revision differs from what
this repo targets (Nov 30 2016 build, kernel 3.14.43), the relocation
offsets emitted by Meraki's build env may have changed and you'll want
to use a donor from your own device.
