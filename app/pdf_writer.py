"""Minimal CJK-capable PDF writer built on the standard library.

Two non-embedded Adobe CJK fonts are used so headings can look bold without
shipping a font file:

* ``STSong-Light``  — serif body text (F1)
* ``STHeiti-Regular`` — heavier face used for bold runs (F2)

Text strings are emitted as UTF-16BE hex with UniGB-UCS2-H encoding, which every
mainstream reader substitutes automatically.

Used by the sample-template download and by contract body generation.
"""
import re

PAGE_WIDTH = 595.28  # A4 in points
PAGE_HEIGHT = 841.89
MARGIN = 56.0
BOTTOM_LIMIT = 56.0

# STSong-Light is a CID font: one CJK glyph is one em wide.
_FULL_WIDTH_THRESHOLD = 0x2E80
_PLACEHOLDER_RE = re.compile(r"\{\{[^{}]*\}\}")

FONT_REGULAR = "F1"
FONT_BOLD = "F2"

# (resource name, base font)
FONTS = (
    (FONT_REGULAR, "STSong-Light"),
    (FONT_BOLD, "STHeiti-Regular"),
)


def text_width(text, size):
    """Approximate rendered width in points (CJK full width, ASCII half)."""
    units = sum(1.0 if ord(char) > _FULL_WIDTH_THRESHOLD else 0.5 for char in text)
    return units * size


def hex_text(text):
    """Encode text as a UTF-16BE hex string for the UniGB-UCS2-H font."""
    return text.encode("utf-16-be").hex().upper()


def atoms(text):
    """Split text into breakable units, keeping ``{{字段}}`` markers whole.

    A placeholder must never be split across lines: extractors join lines with
    newlines, so ``{{违约`` + ``责任}}`` would stop matching the field regex and
    the field would silently disappear.
    """
    parts = []
    position = 0
    for match in _PLACEHOLDER_RE.finditer(text):
        parts.extend(text[position:match.start()])
        parts.append(match.group(0))
        position = match.end()
    parts.extend(text[position:])
    return parts


def wrap(text, size, max_width):
    """Break one hard line into wrapped lines that fit max_width."""
    if not text:
        return [""]
    lines = []
    current = ""
    for atom in atoms(text):
        candidate = current + atom
        if current and text_width(candidate, size) > max_width:
            lines.append(current)
            current = atom
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


class PageBuilder:
    """Accumulate PDF content-stream operators, paginating automatically."""

    def __init__(self):
        self.pages = []
        self.ops = []
        self.y = PAGE_HEIGHT - MARGIN

    # -- layout helpers -----------------------------------------------------
    def _flush_if_full(self, needed):
        if self.y - needed < BOTTOM_LIMIT:
            self.pages.append(self.ops)
            self.ops = []
            self.y = PAGE_HEIGHT - MARGIN

    def space(self, amount):
        self.y -= amount

    def ensure(self, needed):
        """Start a new page when ``needed`` points would overflow."""
        self._flush_if_full(needed)

    @property
    def content_width(self):
        return PAGE_WIDTH - MARGIN * 2

    # -- drawing primitives -------------------------------------------------
    def text_at(self, x, y, value, *, size=11, font=FONT_REGULAR,
                color=(0.09, 0.13, 0.20)):
        """Draw one line at an absolute position (no wrapping)."""
        red, green, blue = color
        self.ops.append(
            f"BT /{font} {size:g} Tf {red:.3f} {green:.3f} {blue:.3f} rg "
            f"1 0 0 1 {x:.2f} {y:.2f} Tm <{hex_text(value)}> Tj ET"
        )

    def rule(self, x1, y1, x2, y2, *, width=0.7, color=(0.72, 0.76, 0.82)):
        self.ops.append(
            f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG {width:g} w "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def rect(self, x, y, width, height, *, stroke=(0.72, 0.76, 0.82),
             fill=None, line_width=0.7):
        ops = []
        if fill:
            ops.append(
                f"{fill[0]:.3f} {fill[1]:.3f} {fill[2]:.3f} rg"
            )
        if stroke:
            ops.append(
                f"{stroke[0]:.3f} {stroke[1]:.3f} {stroke[2]:.3f} RG "
                f"{line_width:g} w"
            )
        ops.append(f"{x:.2f} {y:.2f} {width:.2f} {height:.2f} re")
        ops.append("B" if (fill and stroke) else ("f" if fill else "S"))
        self.ops.append(" ".join(ops))

    def text(self, value, *, size=11, align="left", color=(0.09, 0.13, 0.20),
             line_ratio=1.34, space_after=6, bold=False, indent=0.0,
             space_before=0.0):
        """Draw a paragraph, wrapping and paginating as needed."""
        if space_before:
            self.y -= space_before
        font = FONT_BOLD if bold else FONT_REGULAR
        line_height = size * line_ratio
        max_width = self.content_width - indent
        first = True
        for hard_line in str(value).split("\n"):
            for line in wrap(hard_line, size, max_width):
                self._flush_if_full(line_height)
                x = MARGIN + (indent if first else 0)
                width = text_width(line, size)
                if align == "center":
                    x = (PAGE_WIDTH - width) / 2
                elif align == "right":
                    x = PAGE_WIDTH - MARGIN - width
                self.text_at(x, self.y, line, size=size, font=font, color=color)
                self.y -= line_height
                first = False
        self.y -= space_after

    def divider(self, color=(0.78, 0.82, 0.98), space_before=2, space_after=10):
        self.y -= space_before
        self._flush_if_full(space_after)
        self.rule(MARGIN, self.y, PAGE_WIDTH - MARGIN, self.y, color=color)
        self.y -= space_after

    def finish(self):
        if self.ops:
            self.pages.append(self.ops)
        if not self.pages:
            self.pages.append([])
        return self.pages

    # -- assembly -----------------------------------------------------------
    def build(self):
        """Return the finished document as PDF bytes."""
        return build_pdf(self.finish())


def _assemble(objects):
    out = "%PDF-1.4\n"
    offsets = []
    for number, payload in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{payload}\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n"
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF"
    )
    return out.encode("latin-1")


def build_pdf(pages):
    """Assemble page operator lists into a complete PDF file."""
    page_count = len(pages)
    # 1 catalog, 2 pages tree, then 3 objects per font (Type0, CIDFont, descriptor)
    font_first_id = 3
    page_first_id = font_first_id + len(FONTS) * 3

    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        None,  # pages tree, filled once object ids are known
    ]
    font_ids = []
    for index, (resource, base_font) in enumerate(FONTS):
        type0_id = font_first_id + index * 3
        cid_id = type0_id + 1
        descriptor_id = type0_id + 2
        font_ids.append((resource, type0_id))
        objects.append(
            f"<< /Type /Font /Subtype /Type0 /BaseFont /{base_font} "
            f"/Encoding /UniGB-UCS2-H /DescendantFonts [{cid_id} 0 R] >>"
        )
        objects.append(
            f"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /{base_font} "
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 2 >> "
            f"/FontDescriptor {descriptor_id} 0 R >>"
        )
        objects.append(
            f"<< /Type /FontDescriptor /FontName /{base_font} /Flags 6 "
            "/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 "
            "/Descent -120 /CapHeight 880 /StemV 93 >>"
        )

    kids = " ".join(f"{page_first_id + index * 2} 0 R" for index in range(page_count))
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>"

    font_dict = " ".join(f"/{name} {object_id} 0 R" for name, object_id in font_ids)
    for index, ops in enumerate(pages):
        content_id = page_first_id + index * 2 + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R "
            f"/MediaBox [0 0 {PAGE_WIDTH:.2f} {PAGE_HEIGHT:.2f}] "
            f"/Resources << /Font << {font_dict} >> >> "
            f"/Contents {content_id} 0 R >>"
        )
        stream = "\n".join(ops)
        objects.append(
            f"<< /Length {len(stream.encode('latin-1'))} >>\n"
            f"stream\n{stream}\nendstream"
        )
    return _assemble(objects)
