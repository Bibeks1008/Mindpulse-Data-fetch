# services/api/app/routers/fireflies.py
import os, hmac, hashlib, json, asyncio, logging
from typing import cast

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import JSONResponse
import httpx
from datetime import datetime, timezone
from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv())

router = APIRouter()
log = logging.getLogger("fireflies")

FIREFLIES_API_URL = "https://api.fireflies.ai/graphql"
FIREFLIES_API_KEY = os.getenv("FIREFLIES_API_KEY")
FIREFLIES_WEBHOOK_SECRET = os.getenv("FIREFLIES_WEBHOOK_SECRET")
BACKEND_URL = os.getenv("BACKEND_URL")

if not all([FIREFLIES_API_KEY, FIREFLIES_WEBHOOK_SECRET, BACKEND_URL]):
    raise RuntimeError("Missing Fireflies or backend env vars")

def verify_signature(raw: bytes, sig_header: str | None) -> bool:
    if not sig_header:
        return False
    provided = sig_header.split("=", 1)[-1]  # supports "sha256=<hex>" or "<hex>"
    computed = hmac.new(FIREFLIES_WEBHOOK_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided, computed)

def to_epoch_ms(v):
    """Normalize Fireflies 'date' to epoch ms if it's ISO or seconds."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v if v > 1e12 else v * 1000)
    if isinstance(v, str):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return int(dt.timestamp() * 1000)
        except Exception:
            return v
    return v

TRANSCRIPT_Q = """
query Transcript($id: String!) {
  transcript(id: $id) {
    id
    title
    date
    sentences {
      index
      speaker_name
      text
      start_time
      end_time
    }
  }
}
"""

async def fetch_transcript(http_client: httpx.AsyncClient, meeting_id: str) -> dict | None:  # type: ignore[name-defined]
    headers = {"Authorization": f"Bearer {FIREFLIES_API_KEY}", "Content-Type": "application/json"}
    r = await http_client.post(
        FIREFLIES_API_URL,
        headers=headers,
        json={"query": TRANSCRIPT_Q, "variables": {"id": meeting_id}},
        timeout=20,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("errors"):
        log.warning("GraphQL errors for %s: %s", meeting_id, json.dumps(data["errors"]))
        return None
    tr = (data.get("data") or {}).get("transcript")
    return tr or None

async def refetch_and_forward(http_client: httpx.AsyncClient, meeting_id: str):
    for delay in (2, 5, 10):  # small backoff window
        tr = await fetch_transcript(http_client, meeting_id)
        if tr:
            payload = {
                "id": tr.get("id"),
                "title": tr.get("title"),
                "date": to_epoch_ms(tr.get("date")),
                "sentences": tr.get("sentences") or [],
            }
            try:
                resp = await http_client.post(BACKEND_URL, json=payload, timeout=20)
                resp.raise_for_status()
                log.info("Forwarded transcript %s to backend", meeting_id)
            except httpx.HTTPError as e:
                log.error("Backend POST failed for %s: %r", meeting_id, e)
            return
        await asyncio.sleep(delay)
    log.warning("Gave up fetching transcript after retries: %s", meeting_id)

@router.post("/fireflies")
async def fireflies_webhook(request: Request):
    raw = await request.body()
    if not verify_signature(raw, request.headers.get("x-hub-signature")):
        raise HTTPException(status_code=401, detail="invalid signature")

    event = await request.json()
    meeting_id = event.get("meetingId")
    event_type = (event.get("eventType") or "").lower()

    http_client = cast(httpx.AsyncClient, getattr(request.app.state, "http_client", None))
    if http_client is None:
        raise HTTPException(status_code=503, detail="HTTP client not initialized")

    if meeting_id and "transcription" in event_type and ("complete" in event_type or "completed" in event_type):
        asyncio.create_task(refetch_and_forward(http_client, meeting_id))

    return {"ok": True}
