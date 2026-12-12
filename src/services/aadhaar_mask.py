"""
Masking an Aadhaar's number by itself, on this server (12 Dec 2026).

When an Aadhaar is filed (document_store.save), this reads it with tesseract,
already in the image for services/chat_documents, and nothing leaves the
server. Where it finds the Aadhaar number it blacks out the first eight digits,
as UIDAI's own masked Aadhaar does, keeps only the masked file, and marks it
masked by AUTO so the Applications tab says "Masked automatically, check".

It masks only what is certainly an Aadhaar number: twelve digits, the first
2 to 9, written as 4 + 4 + 4 or as one run, whose Verhoeff check digit (the
one every Aadhaar number carries) is right. A misread digit fails the check,
and then nothing is changed: the document stays "Number not masked" for a
person to mask by hand, as before. A photo is read the right way up first, and
at a quarter turn, half and three quarters if not; it is kept the way the
number was readable. A PDF's first pages are read too (a password-protected
e-Aadhaar cannot be, and stays for a person).

    python -m src.services.aadhaar_mask          # how many Aadhaars are not masked
    python -m src.services.aadhaar_mask --run    # try each of them
"""
import io
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone
from typing import Callable, List, Optional, Tuple

from sqlalchemy.orm import Session

from src.models.inbox import OnboardingDocument

logger = logging.getLogger("gmap_scraper.aadhaar_mask")

AUTO = "auto"
PDF_PAGES = 4
PDF_DPI = 200
# Above and below the digits, as a share of their height, so no stroke shows.
PAD = 0.25

# --- Verhoeff, the Aadhaar number's check digit -----------------------------------------

_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
      [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
      [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
      [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
      [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
      [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def is_aadhaar_number(digits: str) -> bool:
    return bool(re.fullmatch(r"[2-9]\d{11}", digits)) and verhoeff_ok(digits)


# --- Reading the words and where they are ------------------------------------------------

Word = dict  # {"text", "left", "top", "width", "height", "line"}


def tesseract_words(path: str) -> List[Word]:
    """Each word tesseract reads, with its box and the line it is on."""
    if not shutil.which("tesseract"):
        return []
    try:
        out = subprocess.run(["tesseract", path, "stdout", "-l", "eng", "--psm", "11", "tsv"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    words = []
    for row in out.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or not cols[11].strip():
            continue
        try:
            words.append({"text": cols[11].strip(), "left": int(cols[6]), "top": int(cols[7]),
                          "width": int(cols[8]), "height": int(cols[9]),
                          "line": (cols[2], cols[3], cols[4]), "conf": cols[10]})
        except ValueError:
            continue
    return words


def number_boxes(words: List[Word]) -> List[Tuple[int, int, int, int]]:
    """
    Boxes (left, top, right, bottom) over the first eight digits of every Aadhaar
    number among the words: 4 + 4 + 4 on one line, or twelve digits in one word.
    """
    boxes = []
    for line in _lines(words):
        digits = [re.sub(r"\D", "", w["text"]) for w in line]
        for i, d in enumerate(digits):
            if len(d) == 12 and is_aadhaar_number(d):
                w = line[i]
                boxes.append((w["left"], w["top"], w["left"] + round(w["width"] * 8 / 12), w["top"] + w["height"]))
            if i + 2 < len(digits) and all(len(x) == 4 for x in digits[i:i + 3]) \
                    and _close(line[i:i + 3]) and is_aadhaar_number("".join(digits[i:i + 3])):
                a, b = line[i], line[i + 1]
                boxes.append((a["left"], min(a["top"], b["top"]), b["left"] + b["width"],
                              max(a["top"] + a["height"], b["top"] + b["height"])))
    return boxes


def _lines(words: List[Word]) -> List[List[Word]]:
    """
    Words on one line, left to right, grouped by where they sit (tesseract's
    sparse-text mode numbers nearly every word as a line of its own).
    """
    lines: List[List[Word]] = []
    for w in sorted(words, key=lambda w: w["top"] + w["height"] / 2):
        centre = w["top"] + w["height"] / 2
        for line in lines:
            ref = line[-1]
            if abs(centre - (ref["top"] + ref["height"] / 2)) <= 0.6 * max(ref["height"], w["height"], 1):
                line.append(w)
                break
        else:
            lines.append([w])
    for line in lines:
        line.sort(key=lambda w: w["left"])
    return lines


def _close(group: List[Word]) -> bool:
    """Groups of one number sit next to each other, not across the page."""
    for a, b in zip(group, group[1:]):
        if b["left"] - (a["left"] + a["width"]) > 2.5 * max(a["height"], b["height"], 1):
            return False
    return True


def _padded(box, size):
    left, top, right, bottom = box
    pad = max(3, round((bottom - top) * PAD))
    return (max(0, left - pad), max(0, top - pad), min(size[0], right + pad), min(size[1], bottom + pad))


def mask_picture(img, read: Callable[[str], List[Word]] = tesseract_words):
    """
    The picture with the number blacked out, turned the way it was readable,
    or None when no Aadhaar number was found in it.
    """
    from PIL import ImageDraw
    for turn in (0, 90, 180, 270):
        seen = img.rotate(turn, expand=True) if turn else img
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "page.png")
            seen.convert("RGB").save(path)
            boxes = number_boxes(read(path))
        if boxes:
            out = seen.copy()
            draw = ImageDraw.Draw(out)
            for box in boxes:
                draw.rectangle(_padded(box, out.size), fill="black")
            return out
    return None


def _pdf_pages(data: bytes) -> list:
    """The PDF's first pages as pictures; none if it cannot be read (or has a password)."""
    from PIL import Image
    if not shutil.which("pdftoppm"):
        return []
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.pdf")
        with open(src, "wb") as fh:
            fh.write(data)
        try:
            subprocess.run(["pdftoppm", "-png", "-r", str(PDF_DPI), "-f", "1", "-l", str(PDF_PAGES + 1),
                            src, os.path.join(tmp, "p")], capture_output=True, timeout=60, check=True)
        except (OSError, subprocess.SubprocessError):
            return []
        names = sorted(f for f in os.listdir(tmp) if f.endswith(".png"))
        return [Image.open(os.path.join(tmp, f)).copy() for f in names]


def auto_mask(db: Session, doc: OnboardingDocument, read: Callable[[str], List[Word]] = tesseract_words,
              pages: Callable[[bytes], list] = _pdf_pages) -> bool:
    """Mask one Aadhaar if its number can be found for certain. True when it was masked. The caller commits."""
    from PIL import Image, ImageOps
    from src.services import document_store

    if not document_store.needs_mask(doc):
        return False
    data = document_store.read(db, doc)
    if not data:
        return False
    fmt = document_store.MASKABLE.get(doc.content_type)
    out = io.BytesIO()
    if fmt:
        try:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        except Exception:
            return False
        masked = mask_picture(img, read)
        if masked is None:
            return False
        masked = masked.convert("RGB") if fmt == "JPEG" else masked
        masked.save(out, format=fmt, **({"quality": 92} if fmt in ("JPEG", "WEBP") else {}))
    elif doc.content_type == "application/pdf":
        rendered = pages(data)
        # A longer PDF (several documents in one) is left to a person: rebuilt
        # from its first pages it would lose the rest.
        if not rendered or len(rendered) > PDF_PAGES:
            return False
        done = [mask_picture(p, read) for p in rendered]
        if not any(m is not None for m in done):
            return False
        # The whole PDF again, from its pages, the masked ones masked.
        kept = [(m if m is not None else p).convert("RGB") for m, p in zip(done, rendered)]
        kept[0].save(out, format="PDF", save_all=True, append_images=kept[1:], resolution=PDF_DPI)
    else:
        return False
    document_store.put(db, doc, out.getvalue())
    doc.masked_at, doc.masked_by = datetime.now(timezone.utc), AUTO
    logger.info(f"aadhaar_mask event=MASKED doc={doc.document_id} type={doc.content_type}")
    return True


def _run_one(doc_id: str) -> None:
    from src.database import SessionLocal
    db = SessionLocal()
    try:
        doc = db.get(OnboardingDocument, doc_id)
        if doc is not None and auto_mask(db, doc):
            db.commit()
    except Exception:
        logger.warning(f"aadhaar_mask event=FAILED doc={doc_id}", exc_info=True)
        db.rollback()
    finally:
        db.close()


def after_commit(db: Session, doc_id: str) -> None:
    """Try to mask this Aadhaar once it is saved, in the background so the chat is not kept waiting."""
    if "pytest" in sys.modules:
        return
    from sqlalchemy import event

    def go(_session):
        threading.Thread(target=_run_one, args=(doc_id,), name="aadhaar-mask", daemon=True).start()
    event.listen(db, "after_commit", go, once=True)


def main(argv=None) -> int:
    from src.database import SessionLocal
    argv = sys.argv[1:] if argv is None else argv
    db = SessionLocal()
    try:
        waiting = [d for d in db.query(OnboardingDocument).filter(
            OnboardingDocument.doc_type.like("%aadhaar%"), OnboardingDocument.masked_at.is_(None))]
        print(f"{len(waiting)} Aadhaar document(s) not masked.")
        if "--run" not in argv:
            print("Run again with --run to mask the ones whose number can be read for certain.")
            return 0
        masked = 0
        for doc in waiting:
            try:
                if auto_mask(db, doc):
                    db.commit()
                    masked += 1
            except Exception:
                db.rollback()
                logger.warning(f"aadhaar_mask event=FAILED doc={doc.document_id}", exc_info=True)
        print(f"Masked {masked}; {len(waiting) - masked} left for a person to mask by hand.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
