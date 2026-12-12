from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from src.utils.district_names import canonical as canonical_district
from src.database import get_db
from src.models import Business
from src.models.business import CONTACTABLE, HIRING_FOR, NOT_PARTNER
from typing import Optional
from datetime import datetime, timezone
import csv
import io
import os
from fastapi.responses import StreamingResponse, FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel
from typing import List, Optional
from fastapi import HTTPException
from src.services.google_sheets import GoogleSheetsService

class GoogleSheetsExportRequest(BaseModel):
    filters: dict = {}
    selected_ids: List[str] = []
    export_all: bool = False

router = APIRouter(prefix="/api/v1/export", tags=["Export"])

@router.post("/google-sheets")
def export_google_sheets(
    request: GoogleSheetsExportRequest,
    db: Session = Depends(get_db)
):
    try:
        service = GoogleSheetsService()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Google Sheets service error: {str(e)}")

    query = db.query(Business).filter(CONTACTABLE, NOT_PARTNER)

    if not request.export_all:
        if request.selected_ids:
            query = query.filter(Business.business_id.in_(request.selected_ids))
        else:
            filters = request.filters
            if filters.get("is_valid") is not None:
                query = query.filter(Business.is_valid == filters["is_valid"])
            if filters.get("since"):
                # The standard library's parser: dateutil was never installed
                # on the server, and importing it outside the try failed the
                # whole export.
                try:
                    since_dt = datetime.fromisoformat(str(filters["since"]).replace("Z", "+00:00"))
                    query = query.filter(Business.discovered_at >= since_dt)
                except Exception:
                    pass
            if filters.get("category") and filters.get("category") != "All":
                query = query.filter(Business.category == filters["category"])
            if filters.get("state") and filters.get("state") != "All":
                query = query.filter(Business.state == filters["state"])
            if filters.get("district") and filters.get("district") != "All":
                query = query.filter(Business.district == canonical_district(filters["district"]))
            if filters.get("search"):
                search = f"%{filters['search']}%"
                query = query.filter(
                    (Business.name.ilike(search)) |
                    (Business.phone.ilike(search)) |
                    (Business.address.ilike(search))
                )

    query = query.order_by(Business.discovered_at.desc())
    query = query.execution_options(stream_results=True)

    try:
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        sheet = service.create_export_sheet(f"G-Map Scraper Export - {timestamp}")
        worksheet = sheet.sheet1

        service.write_headers(worksheet)
        rows_exported = service.stream_rows_to_sheet(worksheet, query.yield_per(1000))

        return {
            "status": "success",
            "spreadsheet_id": sheet.id,
            "spreadsheet_url": sheet.url,
            "rows_exported": rows_exported
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Google Sheets Export Failed: {str(e)}")

@router.get("/businesses")
def export_businesses(
    since: Optional[datetime] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(500, ge=1, le=1000),
    is_valid: Optional[bool] = None,
    format: str = Query("csv", pattern="^(csv|json|excel)$"),
    # The Business Data tab's filters (13 Nov 2026): the download holds what they show.
    hiring_for: Optional[str] = None,
    state: Optional[str] = None,
    search: Optional[str] = None,
    label: Optional[str] = None,
    db: Session = Depends(get_db)
):
    from src.models.business import hiring_types, labels_of
    from src.routers.businesses import filtered
    query = filtered(db.query(Business).filter(CONTACTABLE, NOT_PARTNER), hiring_for, state, search, label)
    label = {k: v for k, (_, v) in HIRING_FOR.items()}
    found_for = lambda biz: ", ".join(label[t] for t in hiring_types(biz))   # noqa: E731
    stem = "businesses_export" + (f"_{hiring_for.lower()}" if hiring_for else "")
    
    if is_valid is not None:
        query = query.filter(Business.is_valid == is_valid)
    if since:
        query = query.filter(Business.discovered_at >= since)
        
    query = query.order_by(Business.discovered_at.desc())
    # The searched place's PIN for each job, read once rather than per row.
    from src.services import business_pin
    by_job = business_pin.searched(db)
    query = query.execution_options(stream_results=True)
    
    # --- CSV Export Path ---
    if format.lower() == "csv":
        def iter_csv():
            output = io.StringIO()
            # Add UTF-8 BOM so Excel opens it correctly with Unicode
            output.write('\ufeff')
            writer = csv.writer(output)
            
            headers = ["name", "address", "phone", "email", "website", "category", "district", "pincode", "state", "verified", "type", "label"]
            writer.writerow(headers)
            yield output.getvalue()
            output.seek(0)
            output.truncate(0)

            for biz in query.yield_per(1000):
                writer.writerow([
                    biz.name,
                    biz.address,
                    biz.phone,
                    biz.email,
                    biz.website,
                    biz.category,
                    biz.district,
                    business_pin.pin_for(biz, by_job),
                    biz.state,
                    biz.is_valid,
                    found_for(biz),
                    ", ".join(labels_of(biz)),
                ])
                yield output.getvalue()
                output.seek(0)
                output.truncate(0)

        return StreamingResponse(
            iter_csv(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={stem}.csv"}
        )

    # --- Excel (XLSX) Export Path ---
    if format.lower() == "excel":
        import openpyxl
        from openpyxl.cell import WriteOnlyCell
        from tempfile import NamedTemporaryFile
        
        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet("Businesses")
        
        headers = ["name", "address", "phone", "email", "website", "category", "district", "pincode", "state", "verified", "type", "label"]
        ws.append(headers)
        
        for biz in query.yield_per(1000):
            row_data = [
                biz.name,
                biz.address,
                biz.phone,
                biz.email,
                biz.website,
                biz.category,
                biz.district,
                business_pin.pin_for(biz, by_job),
                biz.state,
                biz.is_valid,
                found_for(biz),
                ", ".join(labels_of(biz)),
            ]
            
            # Format phone number as string explicitly
            cells = []
            for idx, val in enumerate(row_data):
                cell = WriteOnlyCell(ws, value=val)
                if idx == 2: # phone column (0-indexed)
                    cell.data_type = 's'
                cells.append(cell)

            ws.append(cells)
        
        with NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
            wb.save(tmp.name)
            tmp_path = tmp.name
            
        return FileResponse(
            path=tmp_path,
            filename=f"{stem}.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            background=BackgroundTask(os.remove, tmp_path)
        )

    # --- JSON Export Path (Backward Compatible) ---
    total = query.count()
    items_db = query.offset((page - 1) * page_size).limit(page_size).all()
    total_pages = (total + page_size - 1) // page_size if page_size else 1
    
    items = []
    for biz in items_db:
        items.append({
            "name": biz.name,
            "address": biz.address,
            "phone": biz.phone,
            "email": biz.email,
            "website": biz.website,
            "category": biz.category,
            "district": biz.district,
            "pincode": business_pin.pin_for(biz, by_job),
            "state": biz.state,
            "verified": biz.is_valid,
            "type": hiring_types(biz),
            "label": labels_of(biz),
        })
    
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_prev": page > 1,
        "export_metadata": {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "filter_since": since.isoformat() if since else None,
            "valid_only": is_valid
        }
    }


# --- The one live sheet -----------------------------------------------------

def _get_setting(db: Session, key: str):
    from src.models import AppSetting
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else None


def _set_setting(db: Session, key: str, value: str):
    from src.models import AppSetting
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    db.commit()


@router.get("/google-sheets/link")
def google_sheet_link(db: Session = Depends(get_db)):
    """
    Where the live sheet is, and if there isn't one yet, what is missing.

    This never creates anything: the page calls it on load, and creating a
    spreadsheet as a side effect of rendering a button would be a surprise.
    """
    from src.services.google_sheets import (
        LIVE_SHEET_KEY, LIVE_SHEET_TITLE, configured_sheet_id,
        live_sheet_owner_email, live_sheet_url, service_account_email,
    )

    # A configured sheet wins over a remembered one: it is what the user
    # pointed at, and the remembered id may predate that choice.
    sheet_id = configured_sheet_id() or _get_setting(db, LIVE_SHEET_KEY)
    if sheet_id:
        return {
            "configured": True,
            "url": live_sheet_url(sheet_id),
            "title": LIVE_SHEET_TITLE,
            "shared_with": live_sheet_owner_email() or None,
            "service_account": service_account_email() or None,
            "reason": None,
        }

    if not os.environ.get("GOOGLE_CREDENTIALS_BASE64"):
        reason = ("No Google service account is configured. Set "
                  "GOOGLE_CREDENTIALS_BASE64 to create the sheet.")
    elif not live_sheet_owner_email():
        reason = ("Set GOOGLE_SHEET_OWNER_EMAIL first, otherwise the sheet is "
                  "created but nobody can open it.")
    else:
        reason = "No sheet yet — choose \u201cCreate the Google Sheet\u201d to make it."

    return {"configured": False, "url": None, "title": LIVE_SHEET_TITLE,
            "shared_with": live_sheet_owner_email() or None,
            "service_account": service_account_email() or None,
            "reason": reason}


@router.post("/google-sheets/sync")
def sync_google_sheet(db: Session = Depends(get_db)):
    """
    Creates the sheet if it does not exist, then rewrites it from the database.

    The same call does both so the button has one meaning: make the sheet match
    what is in the table right now.
    """
    from src.services.google_sheets import (
        LIVE_SHEET_KEY, LIVE_SHEET_TITLE, LiveSheetService, SheetAccessError,
        configured_sheet_id, live_sheet_owner_email, live_sheet_url,
    )

    # Only matters when this app has to create the sheet. A sheet the user
    # already owns needs no share from us.
    if not configured_sheet_id() and not live_sheet_owner_email():
        raise HTTPException(
            status_code=400,
            detail="Set GOOGLE_SHEET_ID to an existing sheet, or "
                   "GOOGLE_SHEET_OWNER_EMAIL so a new one can be shared with "
                   "you. Without either, the sheet would belong to the service "
                   "account alone and nobody could open it.",
        )

    if not os.environ.get("GOOGLE_CREDENTIALS_BASE64"):
        # Missing configuration is the caller's to fix, not a server fault.
        raise HTTPException(
            status_code=400,
            detail="No Google service account is configured. Set "
                   "GOOGLE_CREDENTIALS_BASE64 to the base64 of its JSON key, "
                   "then share the sheet with that account as an Editor.",
        )

    try:
        service = LiveSheetService()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Google credentials could not be read: {str(e)}")

    stored_id = _get_setting(db, LIVE_SHEET_KEY)
    try:
        spreadsheet, sheet_id, created = service.ensure_sheet(stored_id)
        if sheet_id != stored_id:
            _set_setting(db, LIVE_SHEET_KEY, sheet_id)

        query = (
            db.query(Business).filter(CONTACTABLE, NOT_PARTNER)
            .order_by(Business.discovered_at.desc())
            .execution_options(stream_results=True)
        )
        rows = service.replace_contents(spreadsheet, query.yield_per(1000))
    except SheetAccessError as e:
        # Actionable, and the user's to fix, so it is not a 500.
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not update the sheet: {str(e)}")

    return {
        "status": "ok",
        "created": created,
        "rows": rows,
        "url": live_sheet_url(sheet_id),
        "title": LIVE_SHEET_TITLE,
        "shared_with": live_sheet_owner_email(),
    }
