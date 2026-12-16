"""Stamp our own company's electronic seal onto generated contract PDFs.

The stamp is placed on the signature area (the bottom-most "甲方（盖章）" line
on the last pages) so exported / printed contracts carry the company seal.
Only PyMuPDF is used; all failures degrade to returning the original PDF.
"""
import pymupdf

SEAL_WIDTH = 112.0  # points, about 3.95 cm
WHITE_HARD = 244
WHITE_SOFT = 200


def _crop_rgba(rgba, width, height):
    """Crop transparent margins and return PNG bytes (or None if blank)."""
    min_x, min_y, max_x, max_y = width, height, -1, -1
    for y in range(height):
        row = y * width * 4
        for x in range(width):
            if rgba[row + x * 4 + 3] > 8:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if max_x < min_x or max_y < min_y:
        return None
    min_x = max(0, min_x - 2)
    min_y = max(0, min_y - 2)
    max_x = min(width - 1, max_x + 2)
    max_y = min(height - 1, max_y + 2)
    crop_w = max_x - min_x + 1
    crop_h = max_y - min_y + 1
    out = bytearray(crop_w * crop_h * 4)
    for y in range(crop_h):
        src = ((min_y + y) * width + min_x) * 4
        dst = y * crop_w * 4
        out[dst:dst + crop_w * 4] = rgba[src:src + crop_w * 4]
    pix = pymupdf.Pixmap(pymupdf.csRGB, crop_w, crop_h, bytes(out), True)
    while pix.width > 400:
        pix.shrink(1)
    return pix.tobytes("png")


def prepare_seal_png(data):
    """Normalise an uploaded seal image to a transparent-background PNG.

    Transparent PNGs are used as-is. Opaque images (JPG / white-background
    PNG) have near-white pixels turned transparent and blank margins cropped,
    so the stamp does not paint a white box over the contract text.
    """
    pix = pymupdf.Pixmap(data)
    if pix.colorspace is None:
        raise ValueError("unsupported seal image")
    if pix.alpha:
        # Already carries transparency; keep it (downscaling oversized images).
        if pix.width > 400:
            while pix.width > 400:
                pix.shrink(1)
            return pix.tobytes("png")
        return data
    if pix.colorspace.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    width, height = pix.width, pix.height
    samples = pix.samples
    n = pix.n
    rgba = bytearray(width * height * 4)
    for i in range(width * height):
        src = i * n
        r = samples[src]
        g = samples[src + 1]
        b = samples[src + 2]
        m = min(r, g, b)
        if m >= WHITE_HARD:
            alpha = 0
        elif m >= WHITE_SOFT:
            alpha = int(255 * (WHITE_HARD - m) / (WHITE_HARD - WHITE_SOFT))
        else:
            alpha = 255
        dst = i * 4
        rgba[dst] = r
        rgba[dst + 1] = g
        rgba[dst + 2] = b
        rgba[dst + 3] = alpha
    return _crop_rgba(rgba, width, height)


def _find_anchor(doc):
    """Locate the signature line: bottom-most 甲方（盖章） on the last pages."""
    for text in ("甲方（盖章）", "甲方(盖章)"):
        for index in range(doc.page_count - 1, -1, -1):
            page = doc[index]
            rects = page.search_for(text)
            if rects:
                return page, max(rects, key=lambda rect: rect.y1)
    for index in range(doc.page_count - 1, -1, -1):
        page = doc[index]
        rects = page.search_for("甲方")
        if rects:
            return page, max(rects, key=lambda rect: rect.y1)
    return None, None


def stamp_pdf(pdf_bytes, seal_bytes):
    """Return a copy of ``pdf_bytes`` with ``seal_bytes`` stamped on it."""
    try:
        seal_png = prepare_seal_png(seal_bytes)
        if not seal_png:
            return pdf_bytes
        seal_pix = pymupdf.Pixmap(seal_png)
        seal_w, seal_h = seal_pix.width, seal_pix.height
        if not seal_w or not seal_h:
            return pdf_bytes
    except Exception:
        return pdf_bytes

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        page, anchor = _find_anchor(doc)
        if page is None:
            page = doc[doc.page_count - 1]
        width = SEAL_WIDTH
        height = width * seal_h / seal_w
        if anchor is not None:
            center_x = anchor.x0 + anchor.width / 2
            center_y = anchor.y0 + anchor.height / 2
        else:
            # Fallback: lower-left signature area of the last page.
            center_x = 72 + width / 2
            center_y = page.rect.height - 160
        rect = pymupdf.Rect(
            center_x - width / 2, center_y - height / 2,
            center_x + width / 2, center_y + height / 2,
        )
        # Keep the seal inside the printable area.
        page_w, page_h = page.rect.width, page.rect.height
        dx = dy = 0.0
        if rect.x0 < 12:
            dx = 12 - rect.x0
        elif rect.x1 > page_w - 12:
            dx = (page_w - 12) - rect.x1
        if rect.y0 < 12:
            dy = 12 - rect.y0
        elif rect.y1 > page_h - 12:
            dy = (page_h - 12) - rect.y1
        rect = pymupdf.Rect(
            rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy
        )
        page.insert_image(
            rect, stream=seal_png, overlay=True, keep_proportion=True
        )
        return doc.tobytes(deflate=True, garbage=3)
    except Exception:
        return pdf_bytes
    finally:
        doc.close()


def stamp_company_seal(pdf_bytes, db=None):
    """Stamp the configured company seal; returns the input when none is set."""
    if not pdf_bytes:
        return pdf_bytes
    try:
        from .company import company_seal_bytes

        seal = company_seal_bytes(db)
    except Exception:
        seal = None
    if not seal:
        return pdf_bytes
    return stamp_pdf(pdf_bytes, seal)
