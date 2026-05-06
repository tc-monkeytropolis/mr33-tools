#!/usr/bin/env python3
"""
graft_this_module.py - Splice a working donor module's __this_module
section and its relocations into a freshly-built .ko.

Why this exists:
The MR33 diagnostic firmware's kernel was built with vendor patches that
added 8 bytes somewhere in struct module - probably in the MODULE_UNLOAD
region. Our (unpatched) build tree produces __this_module relocations at
offsets that are 8 bytes earlier than what the running kernel expects.
The kernel's module loader walks past where init/exit pointers SHOULD be,
reads garbage as a list_head's "next" pointer, and faults at
load_module+0x1588 every time.

The donor module (a .ko built by Meraki's build env) has its relocations
at the right offsets. By copying:
  - the donor's .gnu.linkonce.this_module section content (mostly zeros,
    plus our module name patched in at offset 12)
  - the donor's .rel.gnu.linkonce.this_module entries (with symbol
    indices remapped to point to OUR init_module/cleanup_module)
... the resulting .ko has the ELF metadata the kernel expects.

The donor and target sections must be the same size (they are, both 344
bytes when both kernels were built with the same set of struct module
configs). The donor must also use the standard 2-relocation pattern
(one for init_module, one for cleanup_module).

Usage: graft_this_module.py <donor.ko> <target.ko> <module_name> <output.ko>

The module_name is the name your module will register itself as in
/proc/modules (max 55 chars). It is patched into the donor's section
content at byte offset 12, replacing the donor's name there.
"""
import struct
import sys


# ----- ELF32 little-endian helpers -----

def parse_header(data):
    return {
        "e_phoff":     struct.unpack_from("<I", data, 0x1c)[0],
        "e_shoff":     struct.unpack_from("<I", data, 0x20)[0],
        "e_phentsize": struct.unpack_from("<H", data, 0x2a)[0],
        "e_phnum":     struct.unpack_from("<H", data, 0x2c)[0],
        "e_shentsize": struct.unpack_from("<H", data, 0x2e)[0],
        "e_shnum":     struct.unpack_from("<H", data, 0x30)[0],
        "e_shstrndx":  struct.unpack_from("<H", data, 0x32)[0],
    }


def parse_sections(data, h):
    sections = []
    for i in range(h["e_shnum"]):
        off = h["e_shoff"] + i * h["e_shentsize"]
        sh = struct.unpack_from("<IIIIIIIIII", data, off)
        sections.append({
            "name": sh[0], "type": sh[1], "flags": sh[2], "addr": sh[3],
            "off":  sh[4], "size": sh[5], "link":  sh[6], "info": sh[7],
            "addralign": sh[8], "entsize": sh[9],
        })
    return sections


def section_name(data, h, sections, idx):
    shstr_off = sections[h["e_shstrndx"]]["off"]
    shstr_size = sections[h["e_shstrndx"]]["size"]
    shstr = data[shstr_off:shstr_off + shstr_size]
    n = sections[idx]["name"]
    end = shstr.find(b"\0", n)
    return shstr[n:end].decode("ascii", errors="replace")


def find_section_idx(data, h, sections, name):
    for i in range(h["e_shnum"]):
        if section_name(data, h, sections, i) == name:
            return i
    return None


def parse_symbols(data, h, sections, symtab_idx):
    symtab = sections[symtab_idx]
    strtab = sections[symtab["link"]]
    strtab_data = data[strtab["off"]:strtab["off"] + strtab["size"]]
    n = symtab["size"] // symtab["entsize"]
    syms = []
    for i in range(n):
        off = symtab["off"] + i * symtab["entsize"]
        st_name, st_value, st_size, st_info, st_other, st_shndx = \
            struct.unpack_from("<IIIBBH", data, off)
        end = strtab_data.find(b"\0", st_name) if st_name else st_name
        sym_name = (strtab_data[st_name:end].decode("ascii", errors="replace")
                    if st_name else "")
        syms.append({"name": sym_name, "shndx": st_shndx})
    return syms


def parse_rels(data, sect):
    n = sect["size"] // sect["entsize"]
    rels = []
    for i in range(n):
        off = sect["off"] + i * sect["entsize"]
        r_offset, r_info = struct.unpack_from("<II", data, off)
        rels.append({"r_offset": r_offset, "r_info": r_info})
    return rels


# ----- main -----

def main():
    if len(sys.argv) != 5:
        print(f"usage: {sys.argv[0]} <donor> <target> <module_name> <output>",
              file=sys.stderr)
        sys.exit(2)

    donor_path, target_path, mod_name, output_path = sys.argv[1:5]

    # struct module's name field is char[MODULE_NAME_LEN] = char[64-sizeof(unsigned long)]
    # = char[60] on 32-bit. We have 56 chars to play with at offset 12 to be safe.
    if len(mod_name.encode()) >= 56:
        sys.exit("error: module name too long (max 55 chars)")

    with open(donor_path, "rb") as f:
        donor = f.read()
    with open(target_path, "rb") as f:
        target = bytearray(f.read())

    dh = parse_header(donor)
    ds = parse_sections(donor, dh)
    th = parse_header(target)
    ts_ = parse_sections(target, th)

    # Locate the relevant sections in both files.
    d_tm_idx     = find_section_idx(donor, dh, ds, ".gnu.linkonce.this_module")
    d_rel_tm_idx = find_section_idx(donor, dh, ds, ".rel.gnu.linkonce.this_module")
    d_symtab_idx = find_section_idx(donor, dh, ds, ".symtab")
    if None in (d_tm_idx, d_rel_tm_idx, d_symtab_idx):
        sys.exit("error: donor missing __this_module / relocs / symtab")

    t_tm_idx     = find_section_idx(target, th, ts_, ".gnu.linkonce.this_module")
    t_rel_tm_idx = find_section_idx(target, th, ts_, ".rel.gnu.linkonce.this_module")
    t_symtab_idx = find_section_idx(target, th, ts_, ".symtab")
    if None in (t_tm_idx, t_rel_tm_idx, t_symtab_idx):
        sys.exit("error: target missing __this_module / relocs / symtab")

    # Pull donor's __this_module content, patch in our module name.
    d_tm = ds[d_tm_idx]
    new_tm = bytearray(donor[d_tm["off"]:d_tm["off"] + d_tm["size"]])
    name_b = mod_name.encode() + b"\0"
    for i in range(12, 12 + 56):
        new_tm[i] = 0
    new_tm[12:12 + len(name_b)] = name_b

    # Sanity: target section must be exactly the same size.
    t_tm = ts_[t_tm_idx]
    if len(new_tm) != t_tm["size"]:
        sys.exit(f"error: __this_module size mismatch "
                 f"(donor {len(new_tm)}, target {t_tm['size']}); "
                 f"are both kernels using the same struct module config?")

    # Look up our symbol indices for init_module and cleanup_module.
    target_syms = parse_symbols(target, th, ts_, t_symtab_idx)
    target_init_idx = next((i for i, s in enumerate(target_syms)
                            if s["name"] == "init_module"), None)
    target_exit_idx = next((i for i, s in enumerate(target_syms)
                            if s["name"] == "cleanup_module"), None)
    if target_init_idx is None or target_exit_idx is None:
        sys.exit("error: target missing init_module/cleanup_module symbols")

    # Map the donor's symbol references to our symbol indices, preserving
    # the relocation offsets and types.
    donor_syms = parse_symbols(donor, dh, ds, d_symtab_idx)
    new_rels = []
    for r in parse_rels(donor, ds[d_rel_tm_idx]):
        donor_sym = donor_syms[r["r_info"] >> 8]
        rtype = r["r_info"] & 0xff
        if donor_sym["name"] == "init_module":
            new_idx = target_init_idx
        elif donor_sym["name"] == "cleanup_module":
            new_idx = target_exit_idx
        else:
            print(f"warning: unexpected donor reloc symbol "
                  f"'{donor_sym['name']}'; passing through unchanged",
                  file=sys.stderr)
            new_idx = r["r_info"] >> 8
        new_rels.append({
            "r_offset": r["r_offset"],
            "r_info": (new_idx << 8) | rtype,
        })

    # Pack new relocation section content.
    new_rel_content = bytearray()
    for r in new_rels:
        new_rel_content.extend(struct.pack("<II", r["r_offset"], r["r_info"]))

    t_rel_tm = ts_[t_rel_tm_idx]
    if len(new_rel_content) != t_rel_tm["size"]:
        sys.exit(f"error: relocation section size mismatch "
                 f"(new {len(new_rel_content)}, target {t_rel_tm['size']}); "
                 f"donor and target should both have 2 relocations here.")

    # Apply patches in place. Sizes match the originals so no offset
    # shuffling is needed.
    out = bytearray(target)
    out[t_tm["off"]:t_tm["off"] + t_tm["size"]] = new_tm
    out[t_rel_tm["off"]:t_rel_tm["off"] + t_rel_tm["size"]] = new_rel_content

    with open(output_path, "wb") as f:
        f.write(out)


if __name__ == "__main__":
    main()
