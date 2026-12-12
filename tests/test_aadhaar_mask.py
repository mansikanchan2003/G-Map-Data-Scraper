"""
Aadhaar numbers masked by DISHA itself (services/aadhaar_mask), only where
the number is certainly an Aadhaar number. tesseract is faked here: the
server's image has it, this machine may not.
"""
import io

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base
from src.services import aadhaar_mask, document_store
from src.services.aadhaar_mask import is_aadhaar_number, number_boxes, verhoeff_ok


def _valid(first11: str) -> str:
    """first11 plus the digit that makes the Verhoeff check pass."""
    return next(first11 + str(d) for d in range(10) if verhoeff_ok(first11 + str(d)))


NUMBER = _valid("23456789012")          # a made-up number with a correct check digit
WRONG = NUMBER[:-1] + str((int(NUMBER[-1]) + 1) % 10)


def _word(text, left, top=100, width=80, height=30):
    return {"text": text, "left": left, "top": top, "width": width, "height": height, "line": ("1", "1", "1")}


def _spaced(number, top=100, left=50):
    return [_word(number[0:4], left, top), _word(number[4:8], left + 100, top), _word(number[8:12], left + 200, top)]


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _photo(fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (400, 250), "white").save(buf, format=fmt)
    return buf.getvalue()


# --- Which numbers are Aadhaar numbers ---------------------------------------------------

def test_the_check_digit_decides():
    assert is_aadhaar_number(NUMBER)
    assert not is_aadhaar_number(WRONG)          # one digit misread


def test_an_aadhaar_never_starts_with_0_or_1():
    assert not is_aadhaar_number(_valid("12345678901"))
    assert not is_aadhaar_number(_valid("02345678901"))


def test_4_4_4_on_one_line_gives_one_box_over_the_first_eight_digits():
    boxes = number_boxes(_spaced(NUMBER))
    assert boxes == [(50, 100, 230, 130)]         # first two groups only; the last four stay


def test_twelve_digits_in_one_word():
    boxes = number_boxes([_word(NUMBER, 40, width=240)])
    assert boxes == [(40, 100, 200, 130)]


def test_a_misread_number_is_left_alone():
    assert number_boxes(_spaced(WRONG)) == []


def test_groups_far_apart_are_not_one_number():
    words = [_word(NUMBER[0:4], 10), _word(NUMBER[4:8], 110), _word(NUMBER[8:12], 900)]
    assert number_boxes(words) == []


def test_words_on_one_row_are_one_line_whatever_tesseract_numbered_them():
    words = _spaced(NUMBER)
    for i, w in enumerate(words):
        w["line"] = (str(i), "1", "1")           # sparse-text mode: a block per word
        w["top"] += i                            # and not quite level
    assert len(number_boxes(words)) == 1


def test_a_phone_number_or_pin_is_not_masked():
    assert number_boxes([_word("9876543210", 10), _word("141001", 200)]) == []


# --- Masking the file --------------------------------------------------------------------

def _aadhaar(db, data, content_type="image/png"):
    doc = document_store.save(db, "+919800000001", "aadhaar_front", data, "Aadhaar.png", content_type)
    db.commit()
    return doc


def test_a_readable_aadhaar_photo_is_masked_and_marked_auto(db):
    doc = _aadhaar(db, _photo())
    assert aadhaar_mask.auto_mask(db, doc, read=lambda path: _spaced(NUMBER))
    db.commit()
    assert doc.masked_by == aadhaar_mask.AUTO and doc.masked_at is not None
    img = Image.open(io.BytesIO(document_store.read(db, doc))).convert("RGB")
    assert img.getpixel((100, 115)) == (0, 0, 0)          # over the first digits
    assert img.getpixel((290, 115)) == (255, 255, 255)    # the last four still show
    assert not document_store.needs_mask(doc)


def test_an_unreadable_photo_stays_for_a_person(db):
    doc = _aadhaar(db, _photo())
    before = document_store.read(db, doc)
    assert not aadhaar_mask.auto_mask(db, doc, read=lambda path: _spaced(WRONG))
    assert document_store.read(db, doc) == before
    assert document_store.needs_mask(doc)


def test_a_sideways_photo_is_read_at_a_turn_and_kept_upright(db):
    doc = _aadhaar(db, _photo())
    calls = []

    def read(path):
        calls.append(path)
        return _spaced(NUMBER) if len(calls) == 2 else []   # readable only at the quarter turn
    assert aadhaar_mask.auto_mask(db, doc, read=read)
    assert Image.open(io.BytesIO(document_store.read(db, doc))).size == (250, 400)


def test_a_pdf_is_rebuilt_from_its_pages_with_the_number_masked(db):
    doc = _aadhaar(db, b"%PDF-1.4 fake", "application/pdf")
    pages = [Image.new("RGB", (400, 250), "white"), Image.new("RGB", (400, 250), "white")]
    seen = []

    def read(path):
        seen.append(path)
        return _spaced(NUMBER) if len(seen) == 1 else []
    assert aadhaar_mask.auto_mask(db, doc, read=read, pages=lambda data: pages)
    out = document_store.read(db, doc)
    assert out.startswith(b"%PDF") and doc.content_type == "application/pdf"
    assert doc.masked_by == aadhaar_mask.AUTO


def test_a_long_or_locked_pdf_is_left_for_a_person(db):
    doc = _aadhaar(db, b"%PDF-1.4 fake", "application/pdf")
    five = [Image.new("RGB", (40, 25), "white")] * 5
    assert not aadhaar_mask.auto_mask(db, doc, read=lambda p: _spaced(NUMBER), pages=lambda d: five)
    assert not aadhaar_mask.auto_mask(db, doc, read=lambda p: _spaced(NUMBER), pages=lambda d: [])


def test_other_documents_are_never_touched(db):
    doc = document_store.save(db, "+919800000001", "pan", _photo(), "PAN.png", "image/png")
    db.commit()
    assert not aadhaar_mask.auto_mask(db, doc, read=lambda path: _spaced(NUMBER))


def test_a_person_confirms_an_automatic_mask(db):
    doc = _aadhaar(db, _photo())
    aadhaar_mask.auto_mask(db, doc, read=lambda path: _spaced(NUMBER))
    document_store.mask(db, doc, [], "kavya@eko.co.in")
    assert doc.masked_by == "kavya@eko.co.in"


def test_no_boxes_is_refused_for_one_not_masked_automatically(db):
    doc = _aadhaar(db, _photo())
    with pytest.raises(ValueError):
        document_store.mask(db, doc, [], "kavya@eko.co.in")
