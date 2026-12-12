"""
Google Drive and onboarding documents: nothing is copied there any more.

Until 11 Dec 2026 submitted documents were copied into a Drive folder per person and the
server copy was then deleted. The admin removed those Drive copies, and documents now
stay only on DISHA's own server (data/onboarding_documents), opened through the Inbox and
Applications with a DISHA sign-in (audit finding AGM-F02: KYC with a third-party cloud
store). This module keeps only what erasing a person still needs: an older record may
still name a Drive file or folder, which services/retention moves to Drive's trash.

Some files were still in Drive on 12 Dec 2026: bring_back() copies them into the table
(python -m src.services.drive_uploads --run [--trash]). Their Aadhaar is masked by hand.
"""
from src.services import google_drive as gd

configured = gd.configured


def waiting(db) -> list:
    """Documents whose file is still only in Google Drive: named there, not in DISHA's table or disk."""
    from src.models.inbox import OnboardingDocument
    from src.services import document_store
    docs = db.query(OnboardingDocument).filter(OnboardingDocument.drive_file_id.isnot(None)).all()
    have = document_store.stored_ids(db, [d.document_id for d in docs])
    return [d for d in docs if d.document_id not in have]


def bring_back(db, trash_after: bool = False) -> dict:
    """
    Copy every document still only in Drive into DISHA's table (12 Dec 2026, Mansi), sealed like
    any other. With trash_after, its Drive copy then goes to Drive's trash (recoverable 30 days).
    An Aadhaar comes in unmasked: the Applications page asks for it to be masked by hand.
    Safe to run again. Returns {"moved", "failed": [(document_id, reason)], "aadhaar_to_mask"}.
    """
    from src.services import document_store
    moved, failed, to_mask = 0, [], 0
    for doc in waiting(db):
        try:
            data = gd.download(doc.drive_file_id)
        except Exception as e:  # noqa: BLE001 - one file's refusal does not stop the rest
            failed.append((doc.document_id, str(e)[:200]))
            continue
        document_store.put(db, doc, data)
        doc.drive_error = None
        db.commit()
        moved += 1
        to_mask += document_store.needs_mask(doc)
        if trash_after:
            try:
                gd.trash(doc.drive_file_id)
                doc.drive_file_id, doc.drive_url = None, None
                db.commit()
            except Exception as e:  # noqa: BLE001
                failed.append((doc.document_id, f"Copied in, but not trashed in Drive: {str(e)[:150]}"))
    return {"moved": moved, "failed": failed, "aadhaar_to_mask": to_mask}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Bring documents still only in Google Drive into DISHA's table")
    ap.add_argument("--run", action="store_true", help="copy them in; without it, only count them")
    ap.add_argument("--trash", action="store_true", help="after copying, move the Drive copy to Drive's trash")
    args = ap.parse_args(argv)
    from src.database import SessionLocal
    db = SessionLocal()
    try:
        left = waiting(db)
        people = len({d.phone for d in left})
        print(f"{len(left)} document(s) of {people} applicant(s) are only in Google Drive.")
        if not args.run:
            print("Add --run to copy them into DISHA (and --trash to move the Drive copies to Drive's trash).")
            return 0
        out = bring_back(db, trash_after=args.trash)
        print(f"Copied in: {out['moved']}. Aadhaar to mask in Applications: {out['aadhaar_to_mask']}.")
        for doc_id, why in out["failed"]:
            print(f"  not copied: document {doc_id}: {why}")
        return 1 if out["failed"] else 0
    finally:
        db.close()


def trash(file_id: str) -> None:
    """Move a file or folder to Drive's trash (services/retention): recoverable there for 30 days."""
    gd.trash(file_id)


if __name__ == "__main__":
    raise SystemExit(main())
