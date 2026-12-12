"""The demo account's own page data (services/demo_account)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from src.database import get_db
from src.models import User
from src.routers.auth import current_user
from src.services import demo_account

router = APIRouter(prefix="/api/v1/demo", tags=["Demo"])


def _demo_or_admin(user: User = Depends(current_user)) -> User:
    if user.role not in (demo_account.DEMO_ROLE, "admin"):
        raise HTTPException(status_code=403, detail="Only the demo account uses this.")
    return user


@router.get("/summary")
def demo_summary(db: Session = Depends(get_db), user: User = Depends(_demo_or_admin)):
    """Messages sent and the leads estimated from them, always labelled Estimated."""
    return demo_account.summary(db)
