#!/usr/bin/env python3
"""
Validate (and optionally correct) the checksum of an AR531x board data blob
as used by Meraki firmware (libmeraki/board_data.cc).

The blob is 0x130 (304) bytes long and starts with the magic "5311".
Layout (big-endian):
    0x00  uint32  magic        ("5311" / 0x35333131)
    0x04  uint16  checksum
    0x06  uint16  rev
    ...

The checksum is a byte-wise unsigned sum (mod 0x10000) over a length that
depends on the rev field. The stored checksum field itself is zeroed before
summing. For revs 3 and 5 the accumulator is seeded with 0x1FE (a quirk
preserved for backward compatibility with older blobs).
"""

import argparse
import struct
import sys

BOARD_DATA_SIZE = 0x130
MAGIC_OFFSET = 0x00
CKSUM_OFFSET = 0x04
REV_OFFSET = 0x06

EXPECTED_MAGIC = b"5311"

# rev -> (initial_accumulator, length_to_sum)
REV_TABLE = {
    0x0F: (0x000, 0x130),
    0x0E: (0x000, 0x10E),
    0x0D: (0x000, 0x0FC),
    0x0C: (0x000, 0x0F8),
    0x0B: (0x000, 0x0F8),
    0x0A: (0x000, 0x0B8),
    0x05: (0x1FE, 0x088),
    0x03: (0x1FE, 0x088),
}


def find_board_data_offset(blob):
    """Scan the blob in 0x1000-byte increments looking for the magic.

    Mirrors the search loop in find_board_data(). Returns the offset of the
    first matching block, or None if no match is found within the blob.
    """
    for offset in range(0, len(blob) - BOARD_DATA_SIZE + 1, 0x1000):
        if blob[offset:offset + 4] == EXPECTED_MAGIC:
            return offset
    # Also check offset 0 explicitly in case the file is exactly the struct.
    if blob[:4] == EXPECTED_MAGIC:
        return 0
    return None


def compute_checksum(board_data):
    """Compute the expected checksum of a 304-byte board_data blob.

    Returns (checksum, rev) on success.
    Raises ValueError if the rev is unknown or the blob is the wrong size.
    """
    if len(board_data) != BOARD_DATA_SIZE:
        raise ValueError(
            f"board_data must be {BOARD_DATA_SIZE} bytes, got {len(board_data)}"
        )

    rev = struct.unpack(">H", board_data[REV_OFFSET:REV_OFFSET + 2])[0]
    if rev not in REV_TABLE:
        raise ValueError(f"unknown board rev 0x{rev:04x}")

    initial, length = REV_TABLE[rev]

    # Zero the checksum field in a working copy before summing.
    buf = bytearray(board_data)
    buf[CKSUM_OFFSET] = 0
    buf[CKSUM_OFFSET + 1] = 0

    cksum = initial
    for i in range(length):
        cksum = (cksum + buf[i]) & 0xFFFF

    return cksum, rev


def get_stored_checksum(board_data):
    return struct.unpack(">H", board_data[CKSUM_OFFSET:CKSUM_OFFSET + 2])[0]


def set_checksum(board_data, cksum):
    """Return a new bytes object with the checksum field updated."""
    buf = bytearray(board_data)
    struct.pack_into(">H", buf, CKSUM_OFFSET, cksum)
    return bytes(buf)


def main():
    ap = argparse.ArgumentParser(
        description="Validate or correct the checksum on a Meraki/AR531x "
                    "board data file."
    )
    ap.add_argument("file", help="board data file (or larger image containing one)")
    ap.add_argument(
        "--fix", action="store_true",
        help="rewrite the file with a corrected checksum if it is wrong"
    )
    ap.add_argument(
        "--output", "-o",
        help="when used with --fix, write the corrected file here instead "
             "of overwriting the input"
    )
    ap.add_argument(
        "--offset", type=lambda x: int(x, 0), default=None,
        help="explicit offset of the board data within the file "
             "(default: auto-scan for the '5311' magic at 0x1000 boundaries)"
    )
    ap.add_argument(
        "--quiet", "-q", action="store_true",
        help="only print on error / mismatch"
    )
    args = ap.parse_args()

    try:
        with open(args.file, "rb") as f:
            blob = f.read()
    except OSError as e:
        print(f"error: cannot read {args.file}: {e}", file=sys.stderr)
        return 2

    if args.offset is not None:
        offset = args.offset
        if blob[offset:offset + 4] != EXPECTED_MAGIC:
            print(
                f"error: no '5311' magic at offset 0x{offset:x}",
                file=sys.stderr,
            )
            return 2
    else:
        offset = find_board_data_offset(blob)
        if offset is None:
            print(
                f"error: could not find '5311' magic anywhere in {args.file}",
                file=sys.stderr,
            )
            return 2

    if offset + BOARD_DATA_SIZE > len(blob):
        print(
            f"error: board data at offset 0x{offset:x} extends past end of file",
            file=sys.stderr,
        )
        return 2

    board_data = blob[offset:offset + BOARD_DATA_SIZE]

    try:
        expected, rev = compute_checksum(board_data)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    stored = get_stored_checksum(board_data)
    ok = (stored == expected)

    if not args.quiet or not ok:
        print(f"file:     {args.file}")
        print(f"offset:   0x{offset:x}")
        print(f"rev:      0x{rev:04x}")
        print(f"stored:   0x{stored:04x}")
        print(f"expected: 0x{expected:04x}")
        print(f"status:   {'OK' if ok else 'MISMATCH'}")

    if ok:
        return 0

    if not args.fix:
        return 1

    # Fix it.
    fixed_board_data = set_checksum(board_data, expected)
    fixed_blob = blob[:offset] + fixed_board_data + blob[offset + BOARD_DATA_SIZE:]

    out_path = args.output or args.file
    try:
        with open(out_path, "wb") as f:
            f.write(fixed_blob)
    except OSError as e:
        print(f"error: cannot write {out_path}: {e}", file=sys.stderr)
        return 2

    print(f"wrote corrected file to {out_path} (checksum 0x{expected:04x})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
