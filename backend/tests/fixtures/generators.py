import io
from pathlib import Path

import fitz
import openpyxl
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def make_digital_pdf(path: Path, pages: list[str], *, encrypt_password: str | None = None) -> Path:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for text in pages:
        y = 740
        for line in text.splitlines():
            c.drawString(72, y, line)
            y -= 16
        c.showPage()
    c.save()

    if encrypt_password:
        doc = fitz.open(stream=buf.getvalue(), filetype="pdf")
        doc.save(
            path,
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw=encrypt_password,
            user_pw=encrypt_password,
        )
        doc.close()
    else:
        path.write_bytes(buf.getvalue())
    return path


def make_text_image_bytes(
    text: str, *, size: tuple[int, int] = (800, 300), fmt: str = "PNG"
) -> bytes:
    img = Image.new("RGB", size, color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 40
    for line in text.splitlines():
        draw.text((40, y), line, fill=(0, 0, 0))
        y += 28
    out = io.BytesIO()
    img.save(out, format=fmt)
    return out.getvalue()


def make_scanned_pdf(path: Path, page_texts: list[str | None]) -> Path:
    doc = fitz.open()
    for text in page_texts:
        page = doc.new_page(width=595, height=842)
        if text is not None:
            img_bytes = make_text_image_bytes(text, fmt="PNG")
            page.insert_image(fitz.Rect(50, 50, 545, 350), stream=img_bytes)
    doc.save(path)
    doc.close()
    return path


def make_multipage_tiff(path: Path, frame_texts: list[str]) -> Path:
    frames = []
    for text in frame_texts:
        img = Image.new("RGB", (600, 250), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((30, 40), text, fill=(0, 0, 0))
        frames.append(img)
    frames[0].save(path, format="TIFF", save_all=True, append_images=frames[1:])
    return path


def make_xlsx(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "Invoices"
    ws1.append(["Exported Report"])
    ws1.append([])
    ws1.append(["Invoice No", "Supplier", "Total"])
    ws1.append(["INV-1001", "Acme Ltd", 1500.00])
    ws1.append(["INV-1002", "Beta Corp", 2500.50])
    ws1.append(["Grand Total", "", 4000.50])

    ws2 = wb.create_sheet("EmptySheet")
    ws2.append([])

    wb.save(path)
    wb.close()
    return path
