"""One spelling per district: LUDHIANA and Ludhiana are one place (12 Dec 2026)."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import src.models  # noqa: F401
from src.database import Base
from src.models import Business, Location
from src.utils.district_names import canonical


@pytest.mark.parametrize("raw, kept", [
    ("LUDHIANA", "Ludhiana"), ("Ludhiana", "Ludhiana"), ("  FAZILKA ", "Fazilka"),
    ("Ferozpur", "Firozpur"), ("FIROZEPUR", "Firozpur"),
    ("Sahibzada Ajit Singh Nagar", "Mohali"), ("S.A.S Nagar", "Mohali"),
    ("Jyotiba Phule Nagar", "Amroha"),
    ("SOUTH 24 PARGANAS", "South 24 Parganas"), ("DADRA AND NAGAR HAVELI", "Dadra and Nagar Haveli"),
    ("BILASPUR(CGH)", "Bilaspur(CGH)"), ("Kaimur (Bhabua)", "Kaimur (Bhabua)"),
    ("", None), (None, None),
])
def test_one_spelling(raw, kept):
    assert canonical(raw) == kept


def test_a_mixed_case_name_is_left_as_written():
    assert canonical("Sri Muktsar Sahib") == "Sri Muktsar Sahib"


def test_saved_rows_get_the_one_spelling():
    assert Business(district="LUDHIANA").district == "Ludhiana"
    assert Location(district="Ferozpur").district == "Firozpur"


def test_the_cleanup_rewrites_old_rows(monkeypatch, capsys):
    from sqlalchemy import text
    from src.services import district_cleanup
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    # Rows written before the validator existed, straight into the table.
    from src.models import SbiBranch
    db.add_all([SbiBranch(branch_code="1", branch_name="A", pincode="141001"), SbiBranch(branch_code="2", branch_name="B", pincode="141002")])
    db.commit()
    db.execute(text("UPDATE sbi_branches SET district = CASE branch_code WHEN '1' THEN 'LUDHIANA' ELSE 'Ludhiana' END"))
    db.commit()
    monkeypatch.setattr("src.database.SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    district_cleanup.main([])
    assert "would change" in capsys.readouterr().out
    assert db.execute(text("SELECT count(*) FROM sbi_branches WHERE district='LUDHIANA'")).scalar() == 1

    district_cleanup.main(["--run"])
    assert db.execute(text("SELECT DISTINCT district FROM sbi_branches")).fetchall() == [("Ludhiana",)]
