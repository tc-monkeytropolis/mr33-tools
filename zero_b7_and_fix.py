#!/usr/bin/env python3
"""
Set the byte at offset 0xB7 of an AR531x board data blob to zero, then
recompute and write a correct checksum.

Operates on either a bare 0x130-byte board data file or a larger image
containing one (auto-scans for the '5311' magic on 0x1000-byte boundaries,
matching the firmware's own search pattern).
"""

import argparse
import sys

# Reuse the validator's logic so the two scripts can't drift apart.
from board_data_checksum import (
    BOARD_DATA_SIZE,
    EXPECTED_MAGIC,
    compute_checksum,
    find_board_data_offset,
    get_stored_checksum,
    set_checksum,
)

TARGET_OFFSET = 0xB7


def main():
    ap = argparse.ArgumentParser(
        description="Zero the byte at offset 0xB7 of a Meraki/AR531x board "
                    "data blob and fix its checksum."
    )
    ap.add_argument("file", help="board data file (or larger image containing one)")
    ap.add_argument(
        "--output", "-o",
        help="write the modified file here instead of overwriting the input"
    )
    ap.add_argument(
        "--offset", type=lambda x: int(x, 0), default=None,
        help="explicit offset of the board data within the file "
             "(default: auto-scan for the '5311' magic at 0x1000 boundaries)"
    )
    ap.add_argument(
        "--quiet", "-q", action="store_true",
        help="suppress informational output"
    )
    args = ap.parse_args()

    try:
        with open(args.file, "rb") as f:
            blob = f.read()
    except OSError as e:
        print(f"error: cannot read {args.file}: {e}", file=sys.stderr)
        return 2

    if args.offset is not None:
        bd_offset = args.offset
        if blob[bd_offset:bd_offset + 4] != EXPECTED_MAGIC:
            print(
                f"error: no '5311' magic at offset 0x{bd_offset:x}",
                file=sys.stderr,
            )
            return 2
    else:
        bd_offset = find_board_data_offset(blob)
        if bd_offset is None:
            print(
                f"error: could not find '5311' magic anywhere in {args.file}",
                file=sys.stderr,
            )
            return 2

    if bd_offset + BOARD_DATA_SIZE > len(blob):
        print(
            f"error: board data at offset 0x{bd_offset:x} extends past end of file",
            file=sys.stderr,
        )
        return 2

    board_data = bytearray(blob[bd_offset:bd_offset + BOARD_DATA_SIZE])

    old_byte = board_data[TARGET_OFFSET]
    old_stored = get_stored_checksum(board_data)

    # Zero the target byte, then recompute the checksum from the modified blob.
    board_data[TARGET_OFFSET] = 0x00

    try:
        new_cksum, rev = compute_checksum(bytes(board_data))
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    board_data = set_checksum(bytes(board_data), new_cksum)

    fixed_blob = (
        blob[:bd_offset]
        + board_data
        + blob[bd_offset + BOARD_DATA_SIZE:]
    )

    out_path = args.output or args.file
    try:
        with open(out_path, "wb") as f:
            f.write(fixed_blob)
    except OSError as e:
        print(f"error: cannot write {out_path}: {e}", file=sys.stderr)
        return 2

    if not args.quiet:
        print(f"file:           {args.file}")
        print(f"board offset:   0x{bd_offset:x}")
        print(f"rev:            0x{rev:04x}")
        print(f"byte @ 0xB7:    0x{old_byte:02x} -> 0x00")
        print(f"checksum:       0x{old_stored:04x} -> 0x{new_cksum:04x}")
        print(f"wrote:          {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
