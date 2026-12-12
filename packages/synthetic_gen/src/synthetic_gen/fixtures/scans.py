"""
Scanned copies of the synthetic drawings (B8, DESIGN.md §17.13): a vector PDF rendered to pixels and saved as an
image-only PDF, as a scanner or a phone would make it, optionally turned, noisy or on grey paper; and pages that are
not drawings (a photo-like image, a page of text) to check what scanned pages are told apart from.
"""
from typing import Optional


def rasterise(pdf: str, out: str, dpi: int = 200, skew: float = 0.0, noise: float = 0.0, paper: int = 255,
              blur: float = 0.0, page: int = 0, seed: int = 1) -> str:
    """Page `page` of `pdf` as an image-only PDF at `dpi`, turned `skew` degrees anticlockwise on screen."""
    import numpy as np
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    doc = pdfium.PdfDocument(pdf)
    try:
        img = doc[page].render(scale=dpi / 72, grayscale=True).to_pil().convert("L")
    finally:
        doc.close()
    if skew:
        img = img.rotate(skew, resample=Image.BILINEAR, fillcolor=255, expand=False)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img).astype(float)
    if paper != 255:
        arr = arr * (paper / 255.0)
    if noise:
        arr += np.random.default_rng(seed).normal(0, noise, arr.shape)
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(out, "PDF", resolution=dpi)
    return out


def photo_pdf(out: str, size=(1190, 842), dpi: int = 100, seed: int = 2) -> str:
    """A page that is one photo-like image (smooth greys and colour, no long straight lines)."""
    import numpy as np
    from PIL import Image, ImageFilter

    w, h = int(size[0] * dpi / 72), int(size[1] * dpi / 72)
    rng = np.random.default_rng(seed)
    base = rng.integers(40, 220, (h // 40 + 1, w // 40 + 1, 3)).astype(np.uint8)
    img = Image.fromarray(base).resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(6))
    img.save(out, "PDF", resolution=dpi)
    return out


def text_pdf(out: str, lines: Optional[list] = None, dpi: int = 150) -> str:
    """A scanned page of typed text (a letter, notes): an image of lines of words, no drawing."""
    from PIL import Image, ImageDraw

    w, h = int(595 * dpi / 72), int(842 * dpi / 72)
    img = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(img)
    lines = lines or [f"Note {i + 1}: the contractor shall verify all dimensions at site before work starts."
                      for i in range(40)]
    for i, line in enumerate(lines):
        d.text((int(0.08 * w), int(0.06 * h) + i * int(0.021 * h)), line, fill=0)
    img.save(out, "PDF", resolution=dpi)
    return out


def combine(out: str, pdfs) -> str:
    """The pages of several PDFs as one set, in order."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    for path in pdfs:
        src = pdfium.PdfDocument(path)
        doc.import_pages(src)
        src.close()
    doc.save(out)
    doc.close()
    return out
