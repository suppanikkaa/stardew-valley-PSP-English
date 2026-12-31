"""SVTX/SVAT/SVFN texture pipeline for the Stardew Valley PSP port data.

Proven formats (validated byte-identical roundtrip on all extracted .tex):

SVTX (texture page, PSP GU paletted, swizzled in 16-byte x 8-row blocks):
  0  char[4] "SVTX"
  4  u16 version = 1
  6  u16 pixel format: 0x0104 = GU_PSM_T4 (4bpp), 0x0105 = GU_PSM_T8 (8bpp)
  8  u16 page width (pixels)        10 u16 buffer height (power of two)
 12  u16 stride (pixels, = width except a few 16px pages with stride 32)
 14  u16 CLUT format = 3 (GU_PSM_8888)
 16  u32 palette entry count (T4: multiple 16-entry banks concatenated;
       T8: single palette, may be truncated below 256 entries)
 20  u32 header size = 32
 24  u32 pixel data offset = 32 + palette_count*4
 28  u32 pixel data length; actual height = length / (stride * bytes-per-pixel)
 32  palette: RGBA8888 entries (R,G,B,A byte order)
 ..  pixel indices, PSP-swizzled; T4 packs low nibble = left pixel

SVAT (atlas index):
  0  char[4] "SVAT"   4 u16 version = 2   6 u16 page count
  8  u32 original-texture count          12 u32 sprite count
 16  u32 page name hashes[page_count]
 ..  texture records[texture_count], 28 bytes each:
       u32 name_hash, u16 width, u16 height, u16 tile_w, u16 tile_h,
       u16 cols, u16 rows, u32 sprite_start, u32 sprite_count, u32 grid_offset
 ..  sprite records[sprite_count], 16 bytes each (all u16):
       src_x, src_y, width, height, page_x, page_y, page_index, palette_bank
 ..  per-texture tile grid: u16[cols*rows] sprite index per tile cell
       (0xffff = empty), at each texture record's grid_offset
     Total size checks out exactly for every pak's index.atl.

SVFN (font, e.g. Fonts/SpriteText.fnt):
  0  char[4] "SVFN"   4 u16 version=1   6 u16 flags   8 u32 glyph count
 48  glyph records, 20 bytes each: u32 codepoint, u16 page_x, u16 page_y,
     u8 width, u8 height, then 8 bytes of metrics (offsets/advance, unused here)
     Glyph bitmaps live in fonts.p0.tex (T4); index 5 = glyph body.
"""
import os, struct
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("PAK_DIR", ".")

# ---------------------------------------------------------------- SVTX
_perm_cache = {}
def _swizzle(pix, stride_bytes, height, inverse=False):
    import numpy as np
    key = (stride_bytes, height, len(pix))
    perm = _perm_cache.get(key)
    if perm is None:
        y, xb = np.mgrid[0:height, 0:stride_bytes]
        swz = (y // 8) * stride_bytes * 8 + (xb // 16) * 128 + (y % 8) * 16 + (xb % 16)
        perm = swz.ravel()
        _perm_cache[key] = perm
    arr = np.frombuffer(pix, dtype=np.uint8)
    if inverse:
        out = np.empty_like(arr); out[perm] = arr[:len(perm)]
    else:
        out = arr[perm]
    return out.tobytes()

class Svtx:
    def __init__(self, data):
        assert data[:4] == b"SVTX", data[:4]
        (self.version, self.fmt, self.width, self.buf_height,
         self.stride, self.clut_fmt) = struct.unpack_from("<HHHHHH", data, 4)
        assert self.version == 1 and self.fmt in (0x104, 0x105) and self.clut_fmt == 3
        self.pal_count, self.header_size, self.pix_offset, self.pix_len = \
            struct.unpack_from("<IIII", data, 16)
        assert self.header_size == 32 and self.pix_offset == 32 + self.pal_count * 4
        assert self.pix_offset + self.pix_len == len(data)
        self.palette = [struct.unpack_from("<BBBB", data, 32 + i * 4)
                        for i in range(self.pal_count)]
        self.bpp = 0.5 if self.fmt == 0x104 else 1
        self.height = int(self.pix_len / (self.stride * self.bpp))
        assert self.height * self.stride * self.bpp == self.pix_len
        raw = _swizzle(data[self.pix_offset:], int(self.stride * self.bpp), self.height)
        if self.fmt == 0x105:
            self.idx = list(raw[:self.width * self.height]) if self.stride == self.width \
                else [raw[y * self.stride + x] for y in range(self.height)
                      for x in range(self.width)]
        else:
            self.idx = []
            sb = int(self.stride * self.bpp)
            for y in range(self.height):
                for x in range(self.width):
                    byte = raw[y * sb + x // 2]
                    self.idx.append(byte & 15 if x % 2 == 0 else byte >> 4)
        self._orig = data

    def encode(self, idx=None):
        idx = self.idx if idx is None else idx
        assert len(idx) == self.width * self.height
        sb = int(self.stride * self.bpp)
        raw = bytearray(sb * self.height)
        if self.fmt == 0x105:
            for y in range(self.height):
                raw[y * sb:y * sb + self.width] = bytes(idx[y * self.width:(y + 1) * self.width])
        else:
            for y in range(self.height):
                for x in range(self.width):
                    v = idx[y * self.width + x]
                    assert 0 <= v < 16
                    if x % 2 == 0:
                        raw[y * sb + x // 2] |= v
                    else:
                        raw[y * sb + x // 2] |= v << 4
        pix = _swizzle(bytes(raw), sb, self.height, inverse=True)
        out = bytearray(self._orig[:self.pix_offset])  # header + palette unchanged
        out += pix
        assert len(out) == len(self._orig)
        return bytes(out)

    def image(self, pal_bank=0):
        off = pal_bank * (16 if self.fmt == 0x104 else 256)
        img = Image.new("RGBA", (self.width, self.height))
        img.putdata([self.palette[off + i] if off + i < len(self.palette)
                     else (255, 0, 255, 255) for i in self.idx])
        return img

    def crop_image(self, x, y, w, h, pal_bank=0):
        off = pal_bank * (16 if self.fmt == 0x104 else 256)
        img = Image.new("RGBA", (w, h))
        img.putdata([self.palette[off + self.idx[(y + dy) * self.width + x + dx]]
                     if off + self.idx[(y + dy) * self.width + x + dx] < len(self.palette)
                     else (255, 0, 255, 255)
                     for dy in range(h) for dx in range(w)])
        return img

# ---------------------------------------------------------------- SVAT
class Svat:
    def __init__(self, data):
        assert data[:4] == b"SVAT"
        self.version, self.page_count = struct.unpack_from("<HH", data, 4)
        self.tex_count, self.sprite_count = struct.unpack_from("<II", data, 8)
        assert self.version == 2
        off = 16
        self.page_hashes = list(struct.unpack_from(f"<{self.page_count}I", data, off))
        off += 4 * self.page_count
        self.textures = []
        for _ in range(self.tex_count):
            h, w, hh, tw, th, cols, rows, start, count, grid = \
                struct.unpack_from("<IHHHHHHIII", data, off)
            self.textures.append(dict(hash=h, width=w, height=hh, tile_w=tw,
                                      tile_h=th, cols=cols, rows=rows,
                                      sprite_start=start, sprite_count=count,
                                      grid_offset=grid))
            off += 28
        self.sprites = []
        for _ in range(self.sprite_count):
            sx, sy, w, h, px, py, page, pal = struct.unpack_from("<8H", data, off)
            self.sprites.append(dict(src_x=sx, src_y=sy, width=w, height=h,
                                     page_x=px, page_y=py, page=page, pal=pal))
            off += 16
        # tile grids must fill the rest of the file exactly
        total = off + 2 * sum(t["cols"] * t["rows"] for t in self.textures)
        assert total == len(data), (total, len(data))
        for t in self.textures:
            n = t["cols"] * t["rows"]
            t["grid"] = list(struct.unpack_from(f"<{n}H", data, t["grid_offset"]))

def load_pak_pages(pak):
    """pages[i] = Svtx for extracted-<pak>/<pak>.p<i>.tex, plus Svat or None."""
    d = os.path.join(ROOT, f"extracted-{pak}")
    pages = {}
    for name in os.listdir(d):
        if name.endswith(".tex") and ".p" in name:
            i = int(name.split(".p")[-1].split(".")[0])
            pages[i] = Svtx(open(os.path.join(d, name), "rb").read())
    atl = os.path.join(d, "index.atl")
    svat = Svat(open(atl, "rb").read()) if os.path.exists(atl) else None
    return pages, svat

def reconstruct(pak, tex_index, pages=None, svat=None):
    """Rebuild an original texture image from its atlas sprites."""
    if pages is None:
        pages, svat = load_pak_pages(pak)
    t = svat.textures[tex_index]
    img = Image.new("RGBA", (t["width"], t["height"]))
    for s in svat.sprites[t["sprite_start"]:t["sprite_start"] + t["sprite_count"]]:
        crop = pages[s["page"]].crop_image(s["page_x"], s["page_y"],
                                           s["width"], s["height"], s["pal"])
        img.paste(crop, (s["src_x"], s["src_y"]))
    return img

# ---------------------------------------------------------------- SVFN
def load_glyphs(font_name="SpriteText"):
    path = os.path.join(ROOT, "extracted-fonts", "Fonts", font_name + ".fnt")
    b = open(path, "rb").read()
    assert b[:4] == b"SVFN"
    count = struct.unpack_from("<I", b, 8)[0]
    glyphs = {}
    for i in range(count):
        cp, x, y, w, h = struct.unpack_from("<IHHBB", b, 48 + 20 * i)
        glyphs[cp] = (x, y, w, h)
    page = Svtx(open(os.path.join(ROOT, "extracted-fonts", "fonts.p0.tex"), "rb").read())
    return glyphs, page

def glyph_mask(ch, glyphs, page):
    """Return (w, h, rows of palette indices) for one SpriteText glyph."""
    x, y, w, h = glyphs[ord(ch)]
    rows = [[page.idx[(y + dy) * page.width + x + dx] for dx in range(w)]
            for dy in range(h)]
    return w, h, rows

# ---------------------------------------------------------------- sheets
def contact_sheet(images, out, max_w=1600):
    """images: list of (label, RGBA image). Shelf-pack with labels."""
    cells = []
    for label, im in images:
        bg = Image.new("RGBA", im.size, (45, 45, 45, 255))
        bg.alpha_composite(im)
        cell = Image.new("RGBA", (max(bg.width, 70), bg.height + 14), (30, 30, 30, 255))
        ImageDraw.Draw(cell).text((2, 2), label, fill=(255, 255, 0, 255))
        cell.paste(bg, (0, 14))
        cells.append(cell)
    x = y = rowh = 0
    pos = []
    for c in cells:
        if x + c.width > max_w and x:
            x, y, rowh = 0, y + rowh, 0
        pos.append((x, y)); x += c.width + 4; rowh = max(rowh, c.height + 4)
    canvas = Image.new("RGBA", (max_w, y + rowh), (25, 25, 25, 255))
    for c, (cx, cy) in zip(cells, pos):
        canvas.paste(c, (cx, cy))
    canvas.save(out)
    return canvas.size

if __name__ == "__main__":
    # byte-identical roundtrip proof over every extracted .tex
    import glob
    files = glob.glob(os.path.join(ROOT, "extracted-*", "**", "*.tex"), recursive=True)
    bad = 0
    for f in files:
        data = open(f, "rb").read()
        if Svtx(data).encode() != data:
            bad += 1; print("ROUNDTRIP FAIL", f)
    print(f"SVTX roundtrip: {len(files) - bad}/{len(files)} byte-identical")
    for atl in sorted(glob.glob(os.path.join(ROOT, "extracted-*", "index.atl"))):
        Svat(open(atl, "rb").read())
    print("SVAT parse: all index.atl OK")
