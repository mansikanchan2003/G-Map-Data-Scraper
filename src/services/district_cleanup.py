"""
Puts existing district names into their one spelling (src/utils/district_names).
New rows already get it on save; this is for the rows saved before 12 Dec 2026.
"""
from src.utils.district_names import canonical


def main(argv=None) -> int:
    """
    python -m src.services.district_cleanup          # what would change
    python -m src.services.district_cleanup --run    # change it
    Rewrites the district of businesses, locations and SBI branches to canonical().
    """
    import sys
    from collections import Counter
    from sqlalchemy import update

    from src.database import SessionLocal
    from src.models import Business, Location, SbiBranch

    argv = sys.argv[1:] if argv is None else argv
    run = "--run" in argv
    db = SessionLocal()
    try:
        for model in (Business, Location, SbiBranch):
            changes = Counter()
            for (old,) in db.query(model.district).distinct():
                new = canonical(old)
                if old and new != old:
                    n = db.query(model).filter(model.district == old).count()
                    changes[(old, new)] = n
                    if run:
                        db.execute(update(model).where(model.district == old).values(district=new))
            if run:
                db.commit()
            print(f"{model.__tablename__}: {sum(changes.values())} rows in {len(changes)} names"
                  + ("" if run else " would change"))
            for (old, new), n in changes.most_common(40):
                print(f"  {old!r} -> {new!r}: {n}")
        if not run:
            print("Nothing changed. Run again with --run to change it.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
