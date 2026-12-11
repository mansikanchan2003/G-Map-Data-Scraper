"""
Google Drive and onboarding documents: nothing is copied there any more.

Until 11 Dec 2026 submitted documents were copied into a Drive folder per person and the
server copy was then deleted. The admin removed those Drive copies, and documents now
stay only on DISHA's own server (data/onboarding_documents), opened through the Inbox and
Applications with a DISHA sign-in (audit finding AGM-F02: KYC with a third-party cloud
store). This module keeps only what erasing a person still needs: an older record may
still name a Drive file or folder, which services/retention moves to Drive's trash.
"""
from src.services import google_drive as gd

configured = gd.configured


def trash(file_id: str) -> None:
    """Move a file or folder to Drive's trash (services/retention): recoverable there for 30 days."""
    gd.trash(file_id)
