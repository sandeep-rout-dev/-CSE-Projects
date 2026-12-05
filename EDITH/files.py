"""File connector: everything E.D.I.T.H. can read, create and edit as files.

Reading:  images (she sees them), PDF, Word, Excel/CSV, PowerPoint, text and code.
Creating: PDF, Word, Excel, edited images, images-to-PDF, merged/extracted PDFs.
New files go to Documents\\EDITH Files and are shown in the chat with Open / Show buttons.
"""
import csv
import ctypes
import datetime as dt
import io
import re
import zipfile
from pathlib import Path

import config

# Hooks set by the app.
deliver = lambda path: None       # noqa: E731  show a finished file in the chat
vision = None                     # (png_bytes, question) -> str


def output_dir() -> Path:
    """Documents\\EDITH Files (follows OneDrive-redirected Documents folders)."""
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)      # CSIDL_PERSONAL
    d = Path(buf.value or Path.home() / "Documents") / "EDITH Files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _new_path(filename: str, ext: str) -> Path:
    """A fresh path in the output folder (never overwrites: adds (2), (3)...)."""
    name = re.sub(r'[<>:"/\\|?*]+', "_", Path(filename or "edith").name).strip() or "edith"
    if not name.lower().endswith(ext):
        name = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name) + ext
    p = output_dir() / name
    i = 2
    while p.exists():
        p = p.with_name(f"{Path(name).stem} ({i}){ext}")
        i += 1
    return p


def _done(p: Path, what: str) -> str:
    deliver(str(p))
    return f"{what}: {p}"


# ------------------------------------------------------------------ reading ---

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}


def describe_image(path: str, question: str = "Describe this image in detail.") -> str:
    """Look at an image file (photo, screenshot, diagram, handwritten notes...) and answer a
    question about it: describe it, read its text, solve what's in it, etc."""
    from PIL import Image
    p = Path(path).expanduser()
    if not p.exists():
        return f"Not found: {p}"
    if vision is None:
        return "Seeing images needs the Gemini brain (internet)."
    img = Image.open(p)
    img.thumbnail((1800, 1800))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG")
    return vision(buf.getvalue(), question)


def read_spreadsheet(path: str, max_rows: int = 200) -> str:
    """Read an Excel (.xlsx) or CSV file and return its rows as text (every sheet)."""
    p = Path(path).expanduser()
    if p.suffix.lower() == ".csv":
        with p.open(newline="", encoding="utf-8-sig", errors="replace") as f:
            rows = list(csv.reader(f))[:max_rows]
        return "\n".join(" | ".join(r) for r in rows) or "(empty)"
    from openpyxl import load_workbook
    wb = load_workbook(p, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        out.append(f"## Sheet: {ws.title}")
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= max_rows:
                out.append("…(more rows)")
                break
            out.append(" | ".join("" if v is None else str(v) for v in row))
    return "\n".join(out)[:30000]


def read_presentation(path: str) -> str:
    """Read the text of a PowerPoint (.pptx) file, slide by slide."""
    p = Path(path).expanduser()
    with zipfile.ZipFile(p) as z:
        slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                        key=lambda n: int(re.search(r"\d+", n.split("/")[-1]).group()))
        out = []
        for i, n in enumerate(slides, 1):
            xml = z.read(n).decode("utf-8", "ignore")
            texts = re.findall(r"<a:t>([^<]*)</a:t>", xml)
            out.append(f"--- Slide {i} ---\n" + " ".join(texts))
    return "\n".join(out)[:30000] or "(no text)"


# ----------------------------------------------------------------- creating ---

def _font(pdf) -> str:
    import logging
    logging.getLogger("fontTools").setLevel(logging.ERROR)     # silence font-subsetting chatter
    logging.getLogger("fpdf").setLevel(logging.ERROR)
    fonts = Path(r"C:\Windows\Fonts")
    if (fonts / "segoeui.ttf").exists():
        pdf.add_font("Segoe", "", str(fonts / "segoeui.ttf"))
        pdf.add_font("Segoe", "B", str(fonts / "segoeuib.ttf"))
        pdf.add_font("Segoe", "I", str(fonts / "segoeuii.ttf") if (fonts / "segoeuii.ttf").exists() else str(fonts / "segoeui.ttf"))
        fallbacks = []
        for name, file in (("SegoeSym", "seguisym.ttf"), ("SegoeEmoji", "seguiemj.ttf"), ("Nirmala", "Nirmala.ttf")):
            if (fonts / file).exists():                         # symbols, emoji, Hindi/Odia scripts
                pdf.add_font(name, "", str(fonts / file))
                fallbacks.append(name)
        if fallbacks:
            pdf.set_fallback_fonts(fallbacks)
        return "Segoe"
    return "Helvetica"


def create_pdf(filename: str, title: str, content: str) -> str:
    """Create a nicely formatted PDF document. `content` is plain text with simple markdown:
    '# Heading', '## Subheading', '- bullet', '1. numbered', **bold**, blank lines between
    paragraphs. Saved in Documents\\EDITH Files and shown to the user."""
    from fpdf import FPDF
    pdf = FPDF()
    pdf.set_margins(20, 18, 20)
    pdf.set_auto_page_break(True, 18)
    fam = _font(pdf)

    def mc(*a, **k):                     # every line starts back at the left margin
        pdf.multi_cell(*a, new_x="LMARGIN", new_y="NEXT", **k)

    pdf.add_page()
    if title:
        pdf.set_font(fam, "B", 20)
        mc(0, 10, title)
        pdf.set_font(fam, "", 9)
        pdf.set_text_color(120, 120, 120)
        pdf.cell(0, 6, dt.datetime.now().strftime("%d %B %Y"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        pdf.ln(4)
    for raw in content.splitlines():
        line = raw.rstrip()
        if not line.strip():
            pdf.ln(3)
            continue
        if re.fullmatch(r"\s*([-*_])\1{2,}\s*", line):            # --- divider
            pdf.ln(2)
            pdf.set_draw_color(200, 200, 200)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
            pdf.ln(4)
            continue
        if line.startswith("#"):
            line = line.replace("**", "")                          # headings are bold already
        if line.startswith("# "):
            pdf.ln(2); pdf.set_font(fam, "B", 15); mc(0, 8, line[2:]); pdf.ln(1)
        elif line.startswith("## ") or line.startswith("### "):
            pdf.ln(1); pdf.set_font(fam, "B", 12.5); mc(0, 7, line.lstrip("#").strip())
        elif re.match(r"^\s*[-*•]\s+", line):
            pdf.set_font(fam, "", 11)
            pdf.set_x(pdf.l_margin + 4)
            mc(0, 6, "•  " + re.sub(r"^\s*[-*•]\s+", "", line), markdown=True)
        elif re.match(r"^\s*\d+[.)]\s+", line):
            pdf.set_font(fam, "", 11)
            pdf.set_x(pdf.l_margin + 4)
            mc(0, 6, line.strip(), markdown=True)
        else:
            pdf.set_font(fam, "", 11)
            mc(0, 6, line, markdown=True)
    p = _new_path(filename or title, ".pdf")
    pdf.output(str(p))
    return _done(p, "Created PDF")


def create_word_document(filename: str, title: str, content: str) -> str:
    """Create a Word (.docx) document. `content` uses the same simple markdown as create_pdf
    ('# Heading', '- bullet', '1. item', **bold**). Saved in Documents\\EDITH Files."""
    from docx import Document
    doc = Document()
    if title:
        doc.add_heading(title, 0)
    for raw in content.splitlines():
        line = raw.rstrip()
        if not line.strip() or re.fullmatch(r"\s*([-*_])\1{2,}\s*", line):
            continue
        if line.startswith("#"):
            line = line.replace("**", "")
        if line.startswith("# "):
            doc.add_heading(line[2:], 1)
            continue
        if line.startswith("## ") or line.startswith("### "):
            doc.add_heading(line.lstrip("#").strip(), 2)
            continue
        style = None
        if re.match(r"^\s*[-*•]\s+", line):
            style, line = "List Bullet", re.sub(r"^\s*[-*•]\s+", "", line)
        elif re.match(r"^\s*\d+[.)]\s+", line):
            style, line = "List Number", re.sub(r"^\s*\d+[.)]\s+", "", line)
        para = doc.add_paragraph(style=style)
        for i, part in enumerate(re.split(r"\*\*", line)):     # **bold** segments
            if part:
                para.add_run(part).bold = bool(i % 2)
    p = _new_path(filename or title, ".docx")
    doc.save(p)
    return _done(p, "Created Word document")


def create_spreadsheet(filename: str, csv_data: str, sheet_name: str = "Sheet1") -> str:
    """Create an Excel (.xlsx) spreadsheet from CSV text (first row = headers). Numbers are
    stored as numbers. Saved in Documents\\EDITH Files."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    rows = list(csv.reader(io.StringIO(csv_data.strip())))
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31] or "Sheet1"
    for r in rows:
        ws.append([_num(v) for v in r])
    if rows:
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F6F78")
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col) + 2
            ws.column_dimensions[col[0].column_letter].width = min(width, 50)
        ws.freeze_panes = "A2"
    p = _new_path(filename, ".xlsx")
    wb.save(p)
    return _done(p, "Created spreadsheet")


def _num(v: str):
    try:
        return int(v) if re.fullmatch(r"-?\d+", v.strip()) else float(v) if re.fullmatch(r"-?\d*\.\d+", v.strip()) else v
    except ValueError:
        return v


def edit_image(path: str, action: str, value: str = "", output_name: str = "") -> str:
    """Edit an image and save the result as a NEW file (the original is never changed).
    action / value:
      resize    '800' (width) or '800x600'
      crop      'left,top,right,bottom' in pixels
      rotate    degrees, e.g. '90'
      flip      'horizontal' or 'vertical'
      grayscale (no value)
      brightness / contrast / sharpness  factor, e.g. '1.3' (1 = unchanged)
      compress  JPEG quality 1-95, e.g. '70'
      convert   'png', 'jpg', 'webp' or 'pdf'
      remove_metadata (no value)"""
    from PIL import Image, ImageEnhance, ImageOps
    src = Path(path).expanduser()
    if not src.exists():
        return f"Not found: {src}"
    img = Image.open(src)
    ext = src.suffix.lower() if src.suffix.lower() in IMAGE_EXT else ".png"
    a, v = action.lower().strip(), (value or "").strip().lower()
    save_kw = {}
    if a == "resize":
        if "x" in v:
            w, h = (int(x) for x in v.split("x"))
        else:
            w = int(v); h = round(img.height * w / img.width)
        img = img.resize((w, h), Image.LANCZOS)
    elif a == "crop":
        img = img.crop(tuple(int(x) for x in v.split(",")))
    elif a == "rotate":
        img = img.rotate(-float(v or 90), expand=True)
    elif a == "flip":
        img = ImageOps.mirror(img) if v.startswith("h") else ImageOps.flip(img)
    elif a in ("grayscale", "greyscale", "black_and_white"):
        img = ImageOps.grayscale(img)
    elif a in ("brightness", "contrast", "sharpness"):
        img = {"brightness": ImageEnhance.Brightness, "contrast": ImageEnhance.Contrast,
               "sharpness": ImageEnhance.Sharpness}[a](img).enhance(float(v or 1.2))
    elif a == "compress":
        ext, save_kw = ".jpg", {"quality": max(1, min(95, int(v or 70))), "optimize": True}
    elif a == "convert":
        ext = "." + (v or "png").replace("jpeg", "jpg").lstrip(".")
    elif a == "remove_metadata":
        img = Image.frombytes(img.mode, img.size, img.tobytes())
    else:
        return "Unknown action. Use resize, crop, rotate, flip, grayscale, brightness, contrast, sharpness, compress, convert or remove_metadata."
    if ext in (".jpg", ".pdf") and img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    p = _new_path(output_name or f"{src.stem}_{a}", ext)
    img.save(p, **save_kw)
    return _done(p, f"Saved edited image ({img.width}x{img.height})")


def images_to_pdf(image_paths: list[str], filename: str = "images") -> str:
    """Combine one or more images (in order) into a single PDF, one image per page."""
    from PIL import Image
    imgs = [Image.open(Path(x).expanduser()).convert("RGB") for x in image_paths]
    if not imgs:
        return "No images given."
    p = _new_path(filename, ".pdf")
    imgs[0].save(p, save_all=True, append_images=imgs[1:], resolution=150)
    return _done(p, f"Created PDF from {len(imgs)} image(s)")


def merge_pdfs(pdf_paths: list[str], filename: str = "merged") -> str:
    """Merge several PDFs (in order) into one PDF."""
    from pypdf import PdfWriter
    w = PdfWriter()
    for x in pdf_paths:
        w.append(str(Path(x).expanduser()))
    p = _new_path(filename, ".pdf")
    w.write(str(p))
    return _done(p, f"Merged {len(pdf_paths)} PDFs")


def extract_pdf_pages(pdf_path: str, pages: str, filename: str = "") -> str:
    """Make a new PDF with only some pages, e.g. pages='1-3,5'. Page numbers start at 1."""
    from pypdf import PdfReader, PdfWriter
    r = PdfReader(str(Path(pdf_path).expanduser()))
    w = PdfWriter()
    for part in pages.replace(" ", "").split(","):
        a, _, b = part.partition("-")
        for n in range(int(a), int(b or a) + 1):
            if 1 <= n <= len(r.pages):
                w.add_page(r.pages[n - 1])
    p = _new_path(filename or Path(pdf_path).stem + f"_pages_{pages}", ".pdf")
    w.write(str(p))
    return _done(p, f"Extracted {len(w.pages)} page(s)")


def generate_image(prompt: str, filename: str = "") -> str:
    """Create a brand-new image from a text description (Gemini image model). Needs a Gemini
    key with image generation enabled (not included in the free tier)."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=config.api_key())
    last = ""
    for model in ("gemini-3.1-flash-image", "gemini-2.5-flash-image", "gemini-nano-banana-2.1"):
        try:
            r = client.models.generate_content(model=model, contents=prompt,
                                               config=types.GenerateContentConfig(response_modalities=["IMAGE", "TEXT"]))
            for part in r.candidates[0].content.parts:
                if part.inline_data:
                    p = _new_path(filename or prompt[:40], ".png")
                    p.write_bytes(part.inline_data.data)
                    return _done(p, "Generated image")
        except Exception as e:  # noqa: BLE001
            last = str(e)
    if "RESOURCE_EXHAUSTED" in last or "429" in last:
        return ("Image generation isn't available on this Gemini key (the free tier has no image "
                "quota). Enabling billing in Google AI Studio turns it on.")
    return f"Couldn't generate an image: {last[:200]}"


def deliver_file(path: str) -> str:
    """Show an existing file to the user in the chat (with Open / Show in folder buttons)."""
    p = Path(path).expanduser()
    if not p.exists():
        return f"Not found: {p}"
    deliver(str(p))
    return f"Shared {p.name} in the chat."


FILE_TOOLS = [describe_image, read_spreadsheet, read_presentation, create_pdf, create_word_document,
              create_spreadsheet, edit_image, images_to_pdf, merge_pdfs, extract_pdf_pages,
              generate_image, deliver_file]
