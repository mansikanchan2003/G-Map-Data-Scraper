"""
The Kiosk Application Form's Leads API, read by DISHA (11 Dec 2026).

GET {KIOSK_FORM_LEADS_URL} (https://kiosk.eko.in/api/leads/v1) returns every lead
the form captured, read-only, a page at a time (limit up to 1000, next_cursor until
null). DISHA signs in with its own key, KIOSK_FORM_API_KEY, sent as a Bearer token;
the form keeps it in LEADS_API_KEYS as "disha:<key>". The key lives only in the
server's .env, never in the repo, the browser or a log.

Without the key nothing is called and the Applications tab shows DISHA's own
applications as before. The whole list is read at most once every CACHE_SECONDS
(the form allows 60 calls a minute); a failed read keeps the last good list and says
so. Deleted applications drop out on the next read, as the list is read whole.
"""
import logging
import os
import threading
import time
from typing import Dict, List, Optional

import requests

logger = logging.getLogger("gmap_scraper.kiosk_form_api")

DEFAULT_URL = "https://kiosk.eko.in/api/leads/v1"
TIMEOUT = 20
PAGE_SIZE = 1000
MAX_PAGES = 20
CACHE_SECONDS = 120

_lock = threading.Lock()
_cache: Dict = {"at": 0.0, "leads": None, "error": None, "read_at": None, "refreshing": False}


def configured() -> bool:
    return bool((os.environ.get("KIOSK_FORM_API_KEY") or "").strip())


def _url() -> str:
    return (os.environ.get("KIOSK_FORM_LEADS_URL") or "").strip() or DEFAULT_URL


def _read_all() -> List[Dict]:
    headers = {"Authorization": f"Bearer {os.environ['KIOSK_FORM_API_KEY'].strip()}", "Accept": "application/json"}
    leads: List[Dict] = []
    cursor: Optional[str] = None
    for _ in range(MAX_PAGES):
        params = {"limit": PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        r = requests.get(_url(), headers=headers, params=params, timeout=TIMEOUT)
        if r.status_code in (401, 404):
            # 404: the form has no keys set; 401: ours is missing or wrong.
            raise RuntimeError(f"the Kiosk form refused the key (HTTP {r.status_code})")
        r.raise_for_status()
        body = r.json()
        if body.get("status") != 0:
            raise RuntimeError(f"the Kiosk form answered: {body.get('message') or body.get('status')}")
        leads.extend(body.get("data") or [])
        cursor = body.get("next_cursor")
        if not cursor:
            return leads
    raise RuntimeError(f"more than {MAX_PAGES * PAGE_SIZE} leads; raise MAX_PAGES")


def _store(got: Optional[List[Dict]], error: Optional[str]) -> None:
    if error is None:
        _cache.update(at=time.monotonic(), leads=got, error=None,
                      read_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    else:  # network, refusal, bad JSON: keep what we had
        logger.warning("Kiosk form leads not read: %s", error)
        _cache.update(at=time.monotonic(), error=error[:200])


def _read() -> None:
    try:
        got, error = _read_all(), None
    except Exception as e:
        got, error = None, str(e)
    with _lock:
        _store(got, error)
        _cache["refreshing"] = False


def leads(force: bool = False) -> Dict:
    """
    {"configured", "leads": [...] or None, "error": str or None, "read_at": ISO time or None}.
    Leads are the API's own records; a failure keeps the last good list.

    Only the first read (or a forced one) waits for the form. After that an old list is
    served at once and a fresh one is read in the background (22 Dec 2026): reading the
    form takes about 4 seconds, and the Applications tab used to wait for it every
    two minutes.
    """
    if not configured():
        return {"configured": False, "leads": None, "error": None, "read_at": None}
    with _lock:
        stale = time.monotonic() - _cache["at"] > CACHE_SECONDS
        if force or (_cache["leads"] is None and (stale or not _cache["at"])):
            try:
                got, error = _read_all(), None
            except Exception as e:
                got, error = None, str(e)
            _store(got, error)
        elif stale and not _cache.get("refreshing"):
            _cache["refreshing"] = True
            threading.Thread(target=_read, name="kiosk-form-leads", daemon=True).start()
        return {"configured": True, "leads": _cache["leads"], "error": _cache["error"], "read_at": _cache["read_at"]}


def peek() -> Optional[List[Dict]]:
    """
    The leads held now, never waiting for the form (the Inbox's source labels, 29 Dec 2026). When
    none are held yet, or the list is old, a read starts in the background for the next call.
    """
    if not configured():
        return None
    with _lock:
        stale = time.monotonic() - _cache["at"] > CACHE_SECONDS
        if (_cache["leads"] is None or stale) and not _cache.get("refreshing"):
            _cache["refreshing"] = True
            threading.Thread(target=_read, name="kiosk-form-leads", daemon=True).start()
        return _cache["leads"]


def warm_in_background() -> None:
    """
    Reads the form's leads once in the background when the API starts (24 Dec 2026, the latency
    review), so the first person to open Applications after a deploy or restart does not wait the
    ~4.7 s the first read takes (measured on live); later reads are the stale-while-refresh above.
    """
    if configured():
        threading.Thread(target=leads, name="kiosk-form-leads-warm", daemon=True).start()


def reset_cache() -> None:
    with _lock:
        _cache.update(at=0.0, leads=None, error=None, read_at=None, refreshing=False)
