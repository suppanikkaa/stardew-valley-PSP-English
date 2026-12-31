"""SVPK/SVST pipeline for the Stardew Valley PSP port data.

Invariants proven on real PSP: entry name hashes and entry order must be
preserved exactly; recomputing hashes causes 'pak: bad entry'.
"""
import hashlib, json, os, struct

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("PAK_DIR", ".")

def lz4_decompress(src, expected):
    p = 0; dst = bytearray()
    while p < len(src):
        token = src[p]; p += 1
        lit = token >> 4
        if lit == 15:
            while True:
                x = src[p]; p += 1; lit += x
                if x != 255: break
        dst += src[p:p+lit]; p += lit
        if p >= len(src): break
        off = src[p] | (src[p+1] << 8); p += 2
        ml = (token & 15) + 4
        if (token & 15) == 15:
            while True:
                x = src[p]; p += 1; ml += x
                if x != 255: break
        start = len(dst) - off
        if start < 0: raise ValueError("bad lz4 offset")
        for i in range(ml):
            dst.append(dst[start+i])
    if len(dst) != expected:
        raise ValueError(f"lz4 size {len(dst)} != {expected}")
    return bytes(dst)

def lz4_compress(data):
    out = bytearray(); table = {}; anchor = 0; i = 0
    def emit(literals, offset=None, match_length=0):
        lit_len = len(literals); token_pos = len(out); out.append(0)
        if lit_len >= 15:
            out[token_pos] |= 0xf0; rest = lit_len - 15
            while rest >= 255:
                out.append(255); rest -= 255
            out.append(rest)
        else:
            out[token_pos] |= lit_len << 4
        out.extend(literals)
        if offset is not None:
            out.extend(struct.pack("<H", offset)); ml = match_length - 4
            if ml >= 15:
                out[token_pos] |= 15; rest = ml - 15
                while rest >= 255:
                    out.append(255); rest -= 255
                out.append(rest)
            else:
                out[token_pos] |= ml
    while i + 4 <= len(data):
        key = data[i:i+4]; candidate = table.get(key); table[key] = i
        if candidate is not None and 0 < i - candidate <= 65535:
            ml = 4
            while i+ml < len(data) and data[candidate+ml] == data[i+ml]:
                ml += 1
            emit(data[anchor:i], i-candidate, ml)
            i += ml; anchor = i
            if i + 4 <= len(data):
                table[data[i:i+4]] = i
        else:
            i += 1
    emit(data[anchor:])
    return bytes(out)

class PakEntry:
    __slots__ = ("index","name","name_hash","offset","packed_size","meta","data")
    def __init__(self, index, name, name_hash, offset, packed_size, meta, data):
        self.index=index; self.name=name; self.name_hash=name_hash
        self.offset=offset; self.packed_size=packed_size; self.meta=meta; self.data=data
    @property
    def compressed(self): return bool(self.meta & 0x10000000)
    @property
    def original_size(self): return self.meta & 0xffffff

def read_pak(path):
    b = open(path,"rb").read()
    magic, version, count, header_size, names_off = struct.unpack_from("<4sIIII", b)
    assert magic == b"SVPK" and version == 1 and header_size == 32, (magic,version,header_size)
    name_offsets = [struct.unpack_from("<I", b, names_off+i*4)[0] for i in range(count)]
    names = [b[names_off+o:b.find(b"\0", names_off+o)].decode() for o in name_offsets]
    entries = []
    for i, name in enumerate(names):
        h, off, size, meta = struct.unpack_from("<IIII", b, 32+i*16)
        original = meta & 0xffffff
        raw = b[off:off+size]
        data = lz4_decompress(raw, original) if meta & 0x10000000 else raw
        assert len(data) == original
        entries.append(PakEntry(i, name, h, off, size, meta, data))
    return entries

def build_pak(entries):
    """entries: list of (name, name_hash, data, compress_bool) in original order."""
    count = len(entries)
    first_offset = (32 + count*16 + 63)//64*64
    packed = []; offset = first_offset
    for name, name_hash, data, compress in entries:
        blob = lz4_compress(data) if compress else data
        # sanity: our compressor must roundtrip
        if compress:
            assert lz4_decompress(blob, len(data)) == data
        packed.append((name, name_hash, offset, blob, len(data), compress))
        offset = (offset + len(blob) + 63)//64*64
    names_off = offset
    name_blob = bytearray(); name_offsets = []
    for name, *_ in packed:
        name_offsets.append(4*count + len(name_blob))
        name_blob += name.encode() + b"\0"
    out = bytearray()
    out += struct.pack("<4sIIII", b"SVPK", 1, count, 32, names_off)
    out += b"\0"*12
    for name, name_hash, entry_off, blob, original, compress in packed:
        meta = (0x10000000 if compress else 0) | original
        out += struct.pack("<IIII", name_hash, entry_off, len(blob), meta)
    out += b"\0"*(first_offset-len(out))
    for name, name_hash, entry_off, blob, original, compress in packed:
        assert len(out) == entry_off
        out += blob
        out += b"\0"*(((len(out)+63)//64*64)-len(out))
    assert len(out) == names_off
    for o in name_offsets:
        out += struct.pack("<I", o)
    out += name_blob
    return bytes(out)

def parse_svst(data):
    magic, version, count = struct.unpack_from("<4sII", data)
    assert magic == b"SVST" and version == 1
    file_hash, header_size, data_offset, data_length, sentinel = struct.unpack_from("<IIIII", data, 12)
    assert header_size == 32 and data_offset == 32 + count*8, (header_size, data_offset, count)
    records = []
    for i in range(count):
        key_hash, off = struct.unpack_from("<II", data, 32+i*8)
        end = data.find(b"\0", data_offset+off)
        records.append((key_hash, data[data_offset+off:end].decode()))
    return file_hash, sentinel, records

def build_svst(file_hash, sentinel, records):
    data_offset = 32 + len(records)*8
    blob = bytearray(); offsets = {}; entries = []
    for key_hash, value in records:
        raw = value.encode()
        if raw not in offsets:
            offsets[raw] = len(blob)+1
            blob += b"\0" + raw
        entries.append((key_hash, offsets[raw]))
    blob += b"\0"
    out = bytearray()
    out += struct.pack("<4sII", b"SVST", 1, len(records))
    out += struct.pack("<IIIII", file_hash, 32, data_offset, len(blob), sentinel)
    for key_hash, off in entries:
        out += struct.pack("<II", key_hash, off)
    out += blob
    # verify
    fh, sent, rec = parse_svst(bytes(out))
    assert fh == file_hash and sent == sentinel and rec == list(records)
    return bytes(out)

def sha256(b): return hashlib.sha256(b).hexdigest()
