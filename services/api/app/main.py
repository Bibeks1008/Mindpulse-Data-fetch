import os
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv())
  # loads from repo root when running via Compose or CLI

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
log = logging.getLogger("api")

# Shared async HTTP client via lifespan (official pattern)
# https://fastapi.tiangolo.com/deployment/manually/
http_client: httpx.AsyncClient | None = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http_client = httpx.AsyncClient(timeout=15)
    log.info("HTTP client ready")
    try:
        yield
    finally:
        await app.state.http_client.aclose()
        log.info("HTTP client closed")

app = FastAPI(lifespan=lifespan)

# Mount routers
from .routers import fireflies  # noqa
app.include_router(fireflies.router, prefix="/webhooks", tags=["fireflies"])

@app.get("/health")
async def health():
    return {"ok": True}
