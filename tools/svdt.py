#!/usr/bin/env python3
"""Parser/rebuilder for SVDT v1 data files (Stardew Valley PSP, data.pak).

Proven structure (validated on all 66 files in extracted-data/Data):
  Header (64 bytes, little-endian):
    +0  char[4]  magic "SVDT"
    +4  u32      version = 1
    +8  u32      hash_a (unknown derivation, preserved verbatim)
    +12 u32      hash_b (schema-related: identical for identical schemas,
                 preserved verbatim)
    +16 u32      record_count
    +20 u16      record_size (multiple of 4)
    +22 u16      field_count
    +24 u32      schema_offset (= 64)
    +28 u32      records_offset (= 64 + 16*field_count, 8-aligned)
    +32 u32      index_offset (records end, padded with zeros to 8)
    +36 u32      string_pool_offset (aux end, zero-padded to 4)
    +40 u32      string_pool_size (pool runs to EOF)
    +44 u32      aux_offset (index end, 8-aligned)
    +48 u32      aux_size
    +52 u32[3]   zero
  Schema: field_count entries of 16 bytes:
    +0 u32 FNV-1a-32(lowercase field name)
    +4 u32 field-name offset in string pool (names are contiguous from
           pool offset 1, in schema order; pool[0] is the empty string)
    +8 u16 offset of the field inside a record
    +10 u8 type, +11 u8 element type (only for type 11), +12 u32 count
           (inline array length, usually 1)
  Types (element sizes): 1:1, 2:1, 3:2, 4:2, 5:4, 6:4, 7:4, 8:8,
    9: string (u32 pool offset), 10: key hash (FNV-1a-32(lowercase key),
    0 = null), 11: list (u32 aux offset + u32 element count; elements
    live in the aux section, aux offset aligned to element size, zero
    padding between lists).
  Records: record_count fixed-size records; string fields hold pool
    offsets, everything else is inline scalars/inline arrays.
  Index: sorted (FNV-1a-32(first-field string, case-sensitive),
    record_index) pairs, one per record; 22 of 66 files have an extra
    (0, 0) sentinel pair at the end (preserved as-is).
  Aux: list element storage (see type 11).
  String pool: NUL-terminated UTF-8 strings, deduplicated; every pool
    string is referenced (field name or string field/list element).

Rebuild strategy: keep header/schema/records/index/aux bytes verbatim,
rebuild only the string pool in its original order (applying any
replacements), and remap every string offset (schema names, record
string fields, aux list-of-string elements). With no replacements the
output is byte-identical. Replacing a string with a different length
only shifts later pool offsets; all references are remapped, the index
is recomputed if a record key string changed, and header pool size is
updated. hash_a/hash_b are preserved because their derivation is
unknown; if the runtime validates them against content, an edited file
may need an in-game test.
"""
import argparse
import json
import re
import struct
import sys
from dataclasses import dataclass, field as dc_field
from pathlib import Path

ELEM_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 8: 8, 9: 4, 10: 4}
CYRILLIC = re.compile(r"[\u0400-\u04ff]")


def fnv1a(data: bytes) -> int:
    h = 2166136261
    for c in data:
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return h


@dataclass
class Field:
    name: str
    name_hash: int
    name_offset: int
    record_offset: int
    type: int
    subtype: int
    count: int


@dataclass
class Svdt:
    path: Path
    raw: bytes
    hash_a: int
    hash_b: int
    record_count: int
    record_size: int
    fields: list
    schema_off: int
    records_off: int
    index_off: int
    pool_off: int
    pool_size: int
    aux_off: int
    aux_size: int
    index: list          # list[(hash, record_index)] without sentinel
    index_sentinel: bool
    pool: list           # list[(offset, text)] in pool order

    # -- helpers ------------------------------------------------------
    @property
    def pool_bytes(self) -> bytes:
        return self.raw[self.pool_off:self.pool_off + self.pool_size]

    def string_at(self, offset: int) -> str:
        pool = self.pool_bytes
        end = pool.index(b"\0", offset)
        return pool[offset:end].decode("utf-8")

    def field_by_name(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    def record_key(self, record_index: int) -> str:
        """First field is the record key (id/key/npc) in every file."""
        f = self.fields[0]
        off = struct.unpack_from(
            "<I", self.raw,
            self.records_off + record_index * self.record_size + f.record_offset)[0]
        return self.string_at(off)

    def string_refs(self):
        """Yield (pool_offset, record_index, field_name, element_index,
        location) for every string reference. location is
        ('record', byte_offset_in_file) or ('aux', byte_offset_in_file)
        pointing at the u32 pool offset."""
        for r in range(self.record_count):
            base = self.records_off + r * self.record_size
            for f in self.fields:
                if f.type == 9:
                    for k in range(f.count):
                        pos = base + f.record_offset + k * 4
                        yield (struct.unpack_from("<I", self.raw, pos)[0],
                               r, f.name, k, pos)
                elif f.type == 11 and f.subtype == 9:
                    aoff, acnt = struct.unpack_from(
                        "<II", self.raw, base + f.record_offset)
                    for k in range(acnt):
                        pos = self.aux_off + aoff + k * 4
                        yield (struct.unpack_from("<I", self.raw, pos)[0],
                               r, f.name, k, pos)

    def type10_values(self):
        vals = set()
        for r in range(self.record_count):
            base = self.records_off + r * self.record_size
            for f in self.fields:
                if f.type == 10:
                    for k in range(f.count):
                        vals.add(struct.unpack_from(
                            "<I", self.raw, base + f.record_offset + k * 4)[0])
                elif f.type == 11 and f.subtype == 10:
                    aoff, acnt = struct.unpack_from(
                        "<II", self.raw, base + f.record_offset)
                    for k in range(acnt):
                        vals.add(struct.unpack_from(
                            "<I", self.raw, self.aux_off + aoff + k * 4)[0])
        return vals


def parse(path) -> Svdt:
    path = Path(path)
    d = path.read_bytes()
    if len(d) < 64 or d[:4] != b"SVDT":
        raise ValueError(f"{path}: bad magic")
    version, hash_a, hash_b = struct.unpack_from("<III", d, 4)
    if version != 1:
        raise ValueError(f"{path}: version {version}")
    record_count, record_size, field_count = struct.unpack_from("<IHH", d, 16)
    (schema_off, records_off, index_off, pool_off, pool_size,
     aux_off, aux_size, zero) = struct.unpack_from("<8I", d, 24)
    if zero != 0 or d[56:64] != b"\0" * 8:
        raise ValueError(f"{path}: nonzero header tail")
    if schema_off != 64 or records_off != 64 + 16 * field_count:
        raise ValueError(f"{path}: schema/records offset mismatch")
    records_end = records_off + record_count * record_size
    if index_off < records_end or index_off % 8 or \
            d[records_end:index_off] != b"\0" * (index_off - records_end):
        raise ValueError(f"{path}: index offset/padding mismatch")
    aux_end = aux_off + aux_size
    if pool_off < aux_end or pool_off % 4 or \
            d[aux_end:pool_off] != b"\0" * (pool_off - aux_end) or \
            pool_off + pool_size != len(d):
        raise ValueError(f"{path}: pool/aux offset mismatch")
    pool = d[pool_off:]
    if not pool or pool[0] != 0 or pool[-1] != 0:
        raise ValueError(f"{path}: pool must start/end with NUL")

    def s(off):
        return pool[off:pool.index(b"\0", off)].decode("utf-8")

    fields = []
    for i in range(field_count):
        name_hash, name_off, rec_off, typ, sub, cnt = struct.unpack_from(
            "<IIHBBI", d, 64 + i * 16)
        name = s(name_off)
        if name_hash != fnv1a(name.lower().encode()):
            raise ValueError(f"{path}: field hash mismatch for {name}")
        fields.append(Field(name, name_hash, name_off, rec_off, typ, sub, cnt))

    idx_n = (aux_off - index_off) // 8
    if (aux_off - index_off) % 8 or idx_n not in (record_count, record_count + 1):
        raise ValueError(f"{path}: index size {idx_n} vs {record_count} records")
    entries = [struct.unpack_from("<II", d, index_off + i * 8)
               for i in range(idx_n)]
    sentinel = idx_n == record_count + 1
    if sentinel:
        if entries[-1] != (0, 0):
            raise ValueError(f"{path}: bad index sentinel {entries[-1]}")
        entries = entries[:-1]
    if [h for h, _ in entries] != sorted(h for h, _ in entries):
        raise ValueError(f"{path}: index not sorted")
    if sorted(v for _, v in entries) != list(range(record_count)):
        raise ValueError(f"{path}: index values not a permutation")

    pool_strings = []
    pos = 0
    while pos < len(pool):
        end = pool.index(b"\0", pos)
        pool_strings.append((pos, pool[pos:end].decode("utf-8")))
        pos = end + 1

    sv = Svdt(path, d, hash_a, hash_b, record_count, record_size, fields,
              schema_off, records_off, index_off, pool_off, pool_size,
              aux_off, aux_size, entries, sentinel, pool_strings)

    # index hashes must match first-field key strings
    for h, r in entries:
        if h != fnv1a(sv.record_key(r).encode()):
            raise ValueError(f"{path}: index hash mismatch record {r}")
    # every string ref must point at a pool string start
    starts = {off for off, _ in pool_strings}
    for off, r, name, k, _pos in sv.string_refs():
        if off not in starts:
            raise ValueError(f"{path}: string ref {name}[{k}] record {r} "
                             f"points mid-string at {off}")
    return sv


def rebuild(sv: Svdt, pool_replacements=None, occurrence_replacements=None):
    """Return (new_bytes, warnings).

    pool_replacements: {pool_offset: new_text} -- replaces that pool
    string for every reference sharing it.
    occurrence_replacements: {(record_index, field_name, element_index):
    new_text} -- repoints only that one reference (new string appended
    to the pool, or an existing identical pool string reused).
    """
    pool_replacements = dict(pool_replacements or {})
    occurrence_replacements = dict(occurrence_replacements or {})
    warnings = []
    field_name_offsets = {f.name_offset for f in sv.fields}
    for off, text in pool_replacements.items():
        if off == 0:
            raise ValueError("refusing to replace pool offset 0 (shared "
                             "empty string); use occurrence replacement")
        if off in field_name_offsets:
            raise ValueError(f"refusing to replace field-name string at {off}")
        if off not in {o for o, _ in sv.pool}:
            raise ValueError(f"pool offset {off} is not a string start")
        if "\0" in text:
            raise ValueError("replacement contains NUL")

    # Rebuild pool in original order, tracking old offset -> new offset.
    new_pool = bytearray()
    offset_map = {}
    text_to_new_offset = {}
    for off, text in sv.pool:
        new_text = pool_replacements.get(off, text)
        offset_map[off] = len(new_pool)
        text_to_new_offset.setdefault(new_text, len(new_pool))
        new_pool += new_text.encode("utf-8") + b"\0"

    out = bytearray(sv.raw[:sv.pool_off]) + new_pool

    # Remap schema field-name offsets.
    for i, f in enumerate(sv.fields):
        struct.pack_into("<I", out, 64 + i * 16 + 4, offset_map[f.name_offset])

    # Resolve occurrence replacements to final pool offsets (append if new).
    occ_offset = {}
    for key, text in occurrence_replacements.items():
        if "\0" in text:
            raise ValueError("replacement contains NUL")
        if text in text_to_new_offset:
            occ_offset[key] = text_to_new_offset[text]
        else:
            occ_offset[key] = len(out) - sv.pool_off
            out += text.encode("utf-8") + b"\0"
            text_to_new_offset[text] = occ_offset[key]

    # Remap every string reference; apply occurrence overrides.
    key_changed = False
    key_field = sv.fields[0].name
    for off, r, name, k, pos in sv.string_refs():
        new_off = occ_offset.get((r, name, k), offset_map[off])
        struct.pack_into("<I", out, pos, new_off)
        if name == key_field and (off in pool_replacements
                                  or (r, name, k) in occurrence_replacements):
            key_changed = True

    if key_changed:
        # Recompute and re-sort the index from the new key strings.
        new_pool_bytes = bytes(out[sv.pool_off:])

        def s2(off):
            return new_pool_bytes[off:new_pool_bytes.index(b"\0", off)].decode()

        entries = []
        for r in range(sv.record_count):
            koff = struct.unpack_from(
                "<I", out, sv.records_off + r * sv.record_size
                + sv.fields[0].record_offset)[0]
            entries.append((fnv1a(s2(koff).encode()), r))
        entries.sort()
        for i, (h, r) in enumerate(entries):
            struct.pack_into("<II", out, sv.index_off + i * 8, h, r)
        warnings.append("record key string changed: index recomputed")

    # Warn if a replaced string was the target of a type-10 key hash.
    replaced_texts = [sv.string_at(o) for o in pool_replacements]
    t10 = sv.type10_values()
    for text in replaced_texts:
        if text and fnv1a(text.lower().encode()) in t10:
            warnings.append(
                f"replaced string {text!r} matches a type-10 key hash in "
                f"this file; that hash now points at the old key")

    struct.pack_into("<I", out, 40, len(out) - sv.pool_off)  # pool_size
    return bytes(out), warnings


def cyrillic_entries(sv: Svdt):
    """Unique Cyrillic pool strings with all referencing occurrences."""
    refs = {}
    for off, r, name, k, _pos in sv.string_refs():
        refs.setdefault(off, []).append((r, name, k))
    out = []
    for off, text in sv.pool:
        if CYRILLIC.search(text):
            out.append({
                "id": f"{sv.path.name}@{off}",
                "file": sv.path.name,
                "pool_offset": off,
                "text_ru": text,
                "refs": [{"record_index": r,
                          "record_key": sv.record_key(r),
                          "field": name,
                          "element_index": k}
                         for r, name, k in refs.get(off, [])],
            })
    return out


def audit_dir(data_dir: Path):
    files = sorted(data_dir.glob("*.dat"))
    summary, entries = [], []
    for p in files:
        sv = parse(p)
        rebuilt, _ = rebuild(sv)
        cyr = cyrillic_entries(sv)
        entries.extend(cyr)
        summary.append({
            "file": p.name,
            "size": len(sv.raw),
            "records": sv.record_count,
            "record_size": sv.record_size,
            "fields": [f.name for f in sv.fields],
            "pool_strings": len(sv.pool),
            "string_refs": sum(1 for _ in sv.string_refs()),
            "aux_size": sv.aux_size,
            "index_sentinel": sv.index_sentinel,
            "cyrillic_unique": len(cyr),
            "cyrillic_refs": sum(len(e["refs"]) for e in cyr),
            "roundtrip_byte_identical": rebuilt == sv.raw,
        })
    return summary, entries


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data_dir", type=Path)
    ap.add_argument("--extract", type=Path,
                    help="write Cyrillic display-string JSON here")
    ap.add_argument("--check", action="store_true",
                    help="parse + roundtrip every file, print summary")
    args = ap.parse_args(argv)
    summary, entries = audit_dir(args.data_dir)
    bad = [s for s in summary if not s["roundtrip_byte_identical"]]
    if args.check or not args.extract:
        for s in summary:
            print(f"{s['file']:35s} records={s['records']:4d} "
                  f"pool_strings={s['pool_strings']:5d} "
                  f"string_refs={s['string_refs']:5d} "
                  f"cyrillic_unique={s['cyrillic_unique']:4d} "
                  f"cyrillic_refs={s['cyrillic_refs']:4d} "
                  f"roundtrip={'OK' if s['roundtrip_byte_identical'] else 'FAIL'}")
        print(f"{len(summary)} files, {len(entries)} unique Cyrillic strings, "
              f"{sum(len(e['refs']) for e in entries)} refs, "
              f"roundtrip failures: {len(bad)}")
    if args.extract:
        doc = {
            "source_dir": str(args.data_dir),
            "note": "All Cyrillic strings in the 66 SVDT files; every one is "
                    "referenced by a display field (displayName/description "
                    "in hats.dat+Boots.dat, label in Bundles.dat). id is "
                    "file@pool_offset, stable for pool_replacements in "
                    "svdt.rebuild().",
            "files": summary,
            "strings": entries,
        }
        args.extract.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                                encoding="utf-8")
        print(f"wrote {args.extract} ({len(entries)} strings)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
