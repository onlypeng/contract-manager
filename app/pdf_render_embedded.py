"""Word-faithful PDF rendering with an embedded CJK font.

The legacy :mod:`app.pdf_writer` references non-embedded Adobe CID fonts
(``STSong-Light``). Viewers substitute those with a font that treats *every*
glyph — including digits and Latin letters — as full width, so ``HT-2026-001``
prints as ``H T - 2 0 2 6 - 0 0 1`` and lines overrun the margin. That is why the
generated PDF never looked like the Word original.

This module instead renders with PyMuPDF and embeds a real CJK font shipped by
the host OS (SimSun / YaHei on Windows, Noto CJK on Linux). ASCII then uses the
font's real proportional metrics and CJK stays full width, matching Word. When
no font or no PyMuPDF is available the caller falls back to the legacy writer,
so the feature degrades gracefully instead of breaking.
"""
import os
import re

from .docx_blocks import hex_color

# Same geometry as the legacy writer so pagination/appearance stay consistent.
PAGE_WIDTH = 595.28  # A4 points
PAGE_HEIGHT = 841.89
MARGIN = 56.0
BOTTOM_LIMIT = 56.0

BODY = (0.09, 0.13, 0.20)
CELL_BORDER = (0.62, 0.66, 0.72)
CELL_SIZE = 10.0
CELL_LINE = 1.35
CELL_PAD = 4.0
DEFAULT_SIZE = 10.5
MAX_SIZE = 26.0
MIN_SIZE = 7.0

_PLACEHOLDER_RE = re.compile(r"\{\{[^{}]*\}\}")
_CACHE = {}

# (path, is_bold). First serif face is preferred for body text to echo Word's
# default 宋体; bold falls back to a heavier face or a faux-bold stroke.
FONT_CANDIDATES = [
    # Windows
    (r"C:\Windows\Fonts\simsun.ttc", False),
    (r"C:\Windows\Fonts\msyh.ttc", False),
    (r"C:\Windows\Fonts\simhei.ttf", True),
    (r"C:\Windows\Fonts\msyhbd.ttc", True),
    (r"C:\Windows\Fonts\SimSun.ttf", False),
    # Linux / Docker (fonts-noto-cjk, fonts-wqy-*)
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc", False),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", False),
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc", True),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", True),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", False),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", False),
    ("/usr/share/fonts/truetype/arphic/uming.ttc", False),
]


def available():
    """Whether embedded rendering can run (PyMuPDF + at least one CJK font)."""
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        return False
    return _font_buffers()[0] is not None


def _extract_face(path):
    """Return single-face font bytes; unwrap TTC collections via fontTools."""
    try:
        from fontTools.ttLib import TTCollection, TTFont
    except ImportError:
        return None
    try:
        if path.lower().endswith((".ttc", ".otc")):
            collection = TTCollection(path)
            if not collection.fonts:
                return None
            face = collection.fonts[0]
            face.flavor = None
        else:
            face = TTFont(path)
            face.flavor = None
        import io
        buffer = io.BytesIO()
        face.save(buffer)
        return buffer.getvalue()
    except Exception:
        return None


def _font_buffers():
    """Return (regular_bytes, bold_bytes) cached, discovering host fonts."""
    if "buffers" in _CACHE:
        return _CACHE["buffers"]
    regular = None
    bold = None
    for path, is_bold in FONT_CANDIDATES:
        if not path or not os.path.isfile(path):
            continue
        data = _extract_face(path)
        if not data:
            continue
        if is_bold:
            if bold is None:
                bold = data
        elif regular is None:
            regular = data
    # A bold face alone is still usable as the regular face.
    if regular is None and bold is not None:
        regular = bold
    _CACHE["buffers"] = (regular, bold)
    return regular, bold


def _font_object(data):
    """A cached PyMuPDF Font used for accurate text measurement."""
    if data is None:
        return None
    key = ("font", id(data))
    if key not in _CACHE:
        import pymupdf
        try:
            _CACHE[key] = pymupdf.Font(fontbuffer=data)
        except Exception:
            _CACHE[key] = None
    return _CACHE[key]


def _clamp(value, low, high, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(number, high))


def _align(value):
    if value == "center":
        return 1
    if value in ("right", "end"):
        return 2
    return 0


def _atoms(text):
    """Split into units, keeping ``{{字段}}`` markers whole when wrapping."""
    parts = []
    pos = 0
    for match in _PLACEHOLDER_RE.finditer(text):
        parts.extend(text[pos:match.start()])
        parts.append(match.group(0))
        pos = match.end()
    parts.extend(text[pos:])
    return parts


class EmbeddedBuilder:
    """Accumulate a paginated PDF using embedded fonts."""

    def __init__(self):
        import pymupdf
        self._pymupdf = pymupdf
        regular, bold = _font_buffers()
        self.regular = regular
        self.bold = bold or regular
        self.measure = _font_object(self.regular)
        self.doc = pymupdf.open()
        self.page = None
        self.fonts = {}
        self.y = 0.0
        self._new_page()

    # -- page / fonts -------------------------------------------------------
    def _new_page(self):
        self.page = self.doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        self.fonts = {}
        self.y = float(MARGIN)

    def _font_name(self, want_bold):
        data = self.bold if want_bold and self.bold else self.regular
        key = "CB" if want_bold and self.bold else "CR"
        if key not in self.fonts:
            self.page.insert_font(fontname=key, fontbuffer=data)
            self.fonts[key] = True
        return key

    # -- helpers ------------------------------------------------------------
    def ensure(self, needed):
        if self.y + needed > PAGE_HEIGHT - BOTTOM_LIMIT:
            self._new_page()

    def fits(self, needed):
        """Whether ``needed`` vertical points fit on the current page."""
        return self.y + needed <= PAGE_HEIGHT - BOTTOM_LIMIT

    @property
    def remaining(self):
        return PAGE_HEIGHT - BOTTOM_LIMIT - self.y

    def space(self, amount):
        self.y += amount

    @property
    def content_width(self):
        return PAGE_WIDTH - MARGIN * 2

    def text_width(self, text, size):
        if self.measure is not None:
            try:
                return self.measure.text_length(text, fontsize=size)
            except Exception:
                pass
        # Last-resort estimate: CJK full width, ASCII half.
        return sum(1.0 if ord(ch) > 0x2E80 else 0.5 for ch in text) * size

    def wrap(self, text, size, max_width):
        if not text:
            return [""]
        lines = []
        current = ""
        for atom in _atoms(text):
            candidate = current + atom
            if current and self.text_width(candidate, size) > max_width:
                lines.append(current)
                current = atom
            else:
                current = candidate
        if current:
            lines.append(current)
        return lines

    # -- drawing ------------------------------------------------------------
    def text_at(self, x, baseline, value, *, size=11, bold=False,
                color=BODY, stroke_bold=False):
        font = self._font_name(bold)
        kwargs = dict(fontname=font, fontsize=size, color=color)
        if stroke_bold:
            kwargs["render_mode"] = 2  # fill + stroke -> heavier face
            kwargs["border_width"] = 0.3
        try:
            self.page.insert_text((x, baseline), value, **kwargs)
        except Exception:
            # A glyph missing from this font must not abort the whole document.
            pass

    def rule(self, x1, y1, x2, y2, *, width=0.7, color=(0.72, 0.76, 0.82)):
        try:
            self.page.draw_line((x1, y1), (x2, y2), color=color, width=width)
        except Exception:
            pass

    def rect(self, x, y, width, height, *, stroke=CELL_BORDER,
             fill=None, line_width=0.7):
        try:
            self.page.draw_rect(
                pymupdf_rect(x, y, x + width, y + height),
                color=stroke, fill=fill, width=line_width,
            )
        except Exception:
            pass

    def text(self, value, *, size=11, align="left", color=BODY,
             line_ratio=1.34, space_after=6, bold=False, indent=0.0,
             space_before=0.0):
        if space_before:
            self.y += space_before
        line_height = size * line_ratio
        max_width = self.content_width - indent
        first = True
        align_code = _align(align)
        for hard_line in str(value).split("\n"):
            for line in self.wrap(hard_line, size, max_width):
                self.ensure(line_height)
                width = self.text_width(line, size)
                x = MARGIN + (indent if first else 0)
                if align_code == 1:
                    x = (PAGE_WIDTH - width) / 2
                elif align_code == 2:
                    x = PAGE_WIDTH - MARGIN - width
                self.text_at(
                    x, self.y + size, line, size=size, bold=bold, color=color,
                    stroke_bold=bold and not self.bold,
                )
                self.y += line_height
                first = False
        self.y += space_after

    def mixed_text(self, runs, *, base_size=DEFAULT_SIZE, align="left",
                   color=BODY, line_ratio=1.4, space_after=6,
                   space_before=0.0, indent=0.0, border_bottom=False):
        """Draw a paragraph whose runs carry different formatting.

        Runs are flattened into (text, style) atoms, wrapped by measured width
        with placeholders kept whole, then painted sequentially on a shared
        baseline so bold/coloured/underlined fragments stay inline.
        """
        if space_before:
            self.y += space_before
        atoms = []
        for run in runs or []:
            value = run.get("text") or ""
            if not value:
                continue
            size = _clamp(run.get("size") or base_size, MIN_SIZE, MAX_SIZE, base_size)
            style = {
                "size": size,
                "bold": bool(run.get("bold")),
                "color": hex_color(run.get("color"), color),
                "underline": bool(run.get("underline")),
            }
            for piece in _atoms(value):
                if piece:
                    atoms.append((piece, style))
        if not atoms:
            self.y += space_after
            return
        max_width = self.content_width - indent
        lines = []
        current = []
        cur_w = 0.0
        for piece, style in atoms:
            width = self.text_width(piece, style["size"])
            if current and cur_w + width > max_width:
                lines.append(current)
                current = []
                cur_w = 0.0
            current.append((piece, style))
            cur_w += width
        if current:
            lines.append(current)

        align_code = _align(align)
        for line_index, line in enumerate(lines):
            line_w = sum(self.text_width(t, s["size"]) for t, s in line)
            line_size = max(s["size"] for _, s in line)
            line_h = line_size * line_ratio
            self.ensure(line_h)
            x = MARGIN + (indent if line_index == 0 else 0)
            if align_code == 1:
                x = (PAGE_WIDTH - line_w) / 2
            elif align_code == 2:
                x = PAGE_WIDTH - MARGIN - line_w
            baseline = self.y + line_size
            for piece, style in line:
                self.text_at(
                    x, baseline, piece, size=style["size"], bold=style["bold"],
                    color=style["color"],
                    stroke_bold=style["bold"] and not self.bold,
                )
                width = self.text_width(piece, style["size"])
                if style["underline"]:
                    self.rule(x, baseline + 1.5, x + width, baseline + 1.5,
                              width=0.4, color=style["color"])
                x += width
            self.y += line_h
        if border_bottom:
            self.rule(MARGIN, self.y + 2, PAGE_WIDTH - MARGIN, self.y + 2,
                      color=(0.78, 0.82, 0.98))
            self.space(6)
        self.y += space_after

    def image(self, data, width=None, height=None, align="left", space_after=6):
        """Place an inline image from raw bytes, scaled to the content width."""
        if not data:
            return
        try:
            info = self._pymupdf.Pixmap(data)
            native_w, native_h = info.width, info.height
        except Exception:
            # Unknown format: let MuPDF try directly with nominal dimensions.
            native_w = native_h = 0
        target_w = width or native_w or self.content_width
        target_h = height or native_h or target_w
        max_w = self.content_width
        if target_w > max_w and target_w > 0:
            scale = max_w / target_w
            target_w, target_h = max_w, target_h * scale
        rect = self._pymupdf.Rect(0, 0, target_w, target_h)
        self.ensure(target_h + space_after)
        align_code = _align(align)
        if align_code == 1:
            x = (PAGE_WIDTH - target_w) / 2
        elif align_code == 2:
            x = PAGE_WIDTH - MARGIN - target_w
        else:
            x = MARGIN
        try:
            self.page.insert_image(
                self._pymupdf.Rect(x, self.y, x + target_w, self.y + target_h),
                stream=data,
            )
            self.y += target_h + space_after
        except Exception:
            pass

    def divider(self, color=(0.78, 0.82, 0.98), space_before=2, space_after=10):
        self.space(space_before)
        self.ensure(space_after)
        self.rule(MARGIN, self.y, PAGE_WIDTH - MARGIN, self.y, color=color)
        self.space(space_after)

    def table(self, rows, widths=None):
        if not rows:
            return
        columns = max(
            sum(max(1, int(cell.get("span") or 1)) for cell in row) for row in rows
        )
        if columns <= 0:
            return
        # Use Word's tblGrid proportions when available; fall back to even
        # columns. This keeps "narrow label / wide content" tables faithful.
        if widths and len(widths) >= columns:
            total = sum(widths[:columns]) or 1.0
            unit = self.content_width / total
            col_edges = [0.0]
            for w in widths[:columns]:
                col_edges.append(col_edges[-1] + w * unit)
            boundaries = col_edges
        else:
            boundaries = [i * (self.content_width / columns)
                          for i in range(columns + 1)]

        def width_at(start_col, span):
            end = min(columns, start_col + span)
            return boundaries[end] - boundaries[start_col]

        for row in rows:
            prepared = []
            max_lines = 1
            col = 0
            for cell in row:
                span = max(1, min(int(cell.get("span") or 1), columns - col))
                width = width_at(col, span)
                available = width - CELL_PAD * 2
                lines = []
                for hard_line in str(cell.get("text") or "").split("\n"):
                    lines.extend(self.wrap(hard_line, CELL_SIZE, max(12.0, available)))
                if not lines:
                    lines = [""]
                max_lines = max(max_lines, len(lines))
                prepared.append((span, lines))
                col += span
            row_height = max_lines * CELL_SIZE * CELL_LINE + CELL_PAD * 2
            self.ensure(row_height)
            top = self.y
            x = MARGIN
            col = 0
            for span, lines in prepared:
                width = width_at(col, span)
                self.rect(x, top, width, row_height)
                baseline = top + CELL_PAD + CELL_SIZE
                for line in lines:
                    if line:
                        self.text_at(x + CELL_PAD, baseline, line,
                                     size=CELL_SIZE, color=BODY)
                    baseline += CELL_SIZE * CELL_LINE
                x += width
                col += span
            self.y += row_height
        self.space(8)

    def build(self, header=None, footer=None):
        # Stamp repeating header/footer on every page. Done at build time
        # because the page count is unknown while laying out the body.
        for head, foot in ((header, footer),):
            if not head and not foot:
                break
            top = MARGIN / 2
            bottom = PAGE_HEIGHT - MARGIN / 2
            for page in self.doc:
                if head:
                    self._stamp(page, head, top, size=8.5, color=(0.45, 0.49, 0.55))
                if foot:
                    self._stamp(page, foot, bottom, size=8.5, color=(0.45, 0.49, 0.55))
        # Embedding the full SimSun face would add ~18 MB. MuPDF subsets to
        # only the glyphs actually used, keeping the contract PDF ~70 KB.
        try:
            self.doc.subset_fonts()
        except Exception:
            pass
        return self.doc.tobytes(garbage=4, deflate=True)

    def _stamp(self, page, text, y, *, size=8.5, color=BODY):
        # Register the embedded font on this specific page (fonts are per-page
        # resources in PDF), using a stable name reserved for stamps.
        try:
            page.insert_font(fontname="CS", fontbuffer=self.regular)
        except Exception:
            return
        for index, line in enumerate(str(text).split("\n")[:3]):
            if not line.strip():
                continue
            width = self.text_width(line, size)
            try:
                page.insert_text(
                    ((PAGE_WIDTH - width) / 2, y + index * (size + 2)),
                    line, fontname="CS", fontsize=size, color=color,
                )
            except Exception:
                pass


def _pymupdf_rect(x0, y0, x1, y1):
    import pymupdf
    return pymupdf.Rect(x0, y0, x1, y1)


def _needs_title(blocks):
    for block in blocks:
        if block.get("type") == "table":
            return True
        if (block.get("text") or "").strip():
            return block.get("align") != "center"
    return True


def _para_height(builder, block):
    """Estimate the vertical points a paragraph block will occupy."""
    runs = block.get("runs") or []
    text = block.get("text") or ""
    size = _clamp(block.get("size") or DEFAULT_SIZE, MIN_SIZE, MAX_SIZE,
                  DEFAULT_SIZE)
    ratio = _clamp(block.get("line_ratio") or 1.4, 1.0, 2.5, 1.4)
    indent = _clamp(block.get("indent"), 0, 80, 0)
    max_width = builder.content_width - indent
    if _runs_are_mixed(runs):
        atoms = []
        for run in runs:
            s = _clamp(run.get("size") or size, MIN_SIZE, MAX_SIZE, size)
            for piece in _atoms(run.get("text") or ""):
                if piece:
                    atoms.append((piece, s))
        line_size = max((s for _, s in atoms), default=size)
    elif text:
        atoms = [(piece, size) for piece in _atoms(text)]
        line_size = size
    else:
        after = _clamp(block.get("space_after"), 0, 24, 6)
        return after if not block.get("border_bottom") else 14 + after
    lines = 0
    current = 0.0
    for piece, s in atoms:
        width = builder.text_width(piece, s)
        if current and current + width > max_width:
            lines += 1
            current = 0.0
        current += width
    if current or not lines:
        lines += 1
    after = block.get("space_after")
    after = _clamp(after, 0, 24, 6) if after is not None else 6
    before = _clamp(block.get("space_before"), 0, 30, 0)
    return before + lines * line_size * ratio + after


def _block_height(builder, block):
    if block.get("type") == "table":
        rows = block.get("rows") or []
        return len(rows) * (CELL_SIZE * CELL_LINE + CELL_PAD * 2) + 8
    return _para_height(builder, block)


def build_contract_pdf(blocks, title=None, images=None, headers=None):
    """Render ordered DOCX blocks into an embedded-font PDF byte string."""
    builder = EmbeddedBuilder()
    images = images or {}
    if title and _needs_title(blocks):
        builder.text(title, size=16, align="center", color=BODY, space_after=10)
    for index, block in enumerate(blocks):
        if block.get("type") == "table":
            builder.table(block.get("rows") or [], widths=block.get("widths"))
            continue
        image = images.get(block.get("image_id")) if block.get("image_id") else None
        if image:
            builder.image(
                image.get("bytes"), width=image.get("width"),
                height=image.get("height"),
                align=_align_name(block.get("align")),
            )
        height = _para_height(builder, block)
        # keepLines: never split the paragraph across a page boundary when it
        # can fit on a fresh page at all.
        if block.get("keep_lines") and height <= (PAGE_HEIGHT - BOTTOM_LIMIT - MARGIN):
            if not builder.fits(height):
                builder._new_page()
        # keepNext: keep this paragraph with the following one; if both fit on
        # a fresh page but not the current one, break before this paragraph.
        if block.get("keep_next") and index + 1 < len(blocks):
            following = _block_height(builder, blocks[index + 1])
            pair = height + following
            if pair <= (PAGE_HEIGHT - BOTTOM_LIMIT - MARGIN) and not builder.fits(pair):
                builder._new_page()
        # widowControl: if only one line would remain at the bottom, push the
        # paragraph to the next page so it does not leave a lone first line.
        if block.get("widow_control") and height > builder.remaining:
            size = _clamp(block.get("size") or DEFAULT_SIZE, MIN_SIZE, MAX_SIZE,
                          DEFAULT_SIZE)
            ratio = _clamp(block.get("line_ratio") or 1.4, 1.0, 2.5, 1.4)
            if height > size * ratio * 2 and height <= (PAGE_HEIGHT - BOTTOM_LIMIT - MARGIN):
                builder._new_page()
        _draw_paragraph(builder, block)
    headers = headers or {}
    return builder.build(
        header=headers.get("header") or None,
        footer=headers.get("footer") or None,
    )


def build_contract_pdf_from_paragraphs(paragraphs, title=None):
    """Render the flat paragraph list used for PDF / DOC sources."""
    builder = EmbeddedBuilder()
    if title:
        builder.text(title, size=16, align="center", color=BODY, space_after=10)
    for paragraph in paragraphs:
        _draw_paragraph(builder, {
            "text": paragraph.get("text") or "",
            "align": paragraph.get("align"),
            "bold": paragraph.get("bold"),
            "size": paragraph.get("size"),
        })
    return builder.build()


def _align_name(value):
    """Map Word alignment to the string the builder's text() expects."""
    if value == "center":
        return "center"
    if value in ("right", "end"):
        return "right"
    return "left"


def _runs_are_mixed(runs):
    """True when runs differ in bold/size/color/underline from each other."""
    if len(runs) < 2:
        return False
    signatures = {
        (bool(r.get("bold")), r.get("size"), r.get("color"),
         bool(r.get("underline")))
        for r in runs
    }
    return len(signatures) > 1


def _draw_paragraph(builder, block):
    text = block.get("text") or ""
    after = block.get("space_after")
    if not text.strip():
        if block.get("border_bottom"):
            builder.ensure(6)
            builder.rule(MARGIN, builder.y, PAGE_WIDTH - MARGIN, builder.y,
                         color=(0.78, 0.82, 0.98))
            builder.space(8)
        else:
            builder.space(_clamp(after, 0, 24, 6) if after else 6)
        return
    size = _clamp(block.get("size") or DEFAULT_SIZE, MIN_SIZE, MAX_SIZE,
                  DEFAULT_SIZE)
    before = _clamp(block.get("space_before"), 0, 30, 0)
    color = hex_color(block.get("color"), BODY)
    runs = block.get("runs") or []
    if _runs_are_mixed(runs):
        builder.mixed_text(
            runs, base_size=size, align=_align_name(block.get("align")),
            color=color,
            line_ratio=_clamp(block.get("line_ratio") or 1.4, 1.0, 2.5, 1.4),
            space_after=_clamp(after, 0, 24, 6) if after is not None else 6,
            space_before=before,
            indent=_clamp(block.get("indent"), 0, 80, 0),
            border_bottom=bool(block.get("border_bottom")),
        )
        return
    builder.text(
        text,
        size=size,
        align=_align_name(block.get("align")),
        color=color,
        line_ratio=_clamp(block.get("line_ratio") or 1.4, 1.0, 2.5, 1.4),
        space_after=_clamp(after, 0, 24, 6) if after is not None else 6,
        space_before=before,
        bold=bool(block.get("bold")),
        indent=_clamp(block.get("indent"), 0, 80, 0),
    )
    if block.get("border_bottom"):
        builder.rule(MARGIN, builder.y + 2, PAGE_WIDTH - MARGIN, builder.y + 2,
                     color=(0.78, 0.82, 0.98))
