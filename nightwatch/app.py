"""FastAPI routes, JSON parse, error mapping (plan §2, §4).

GET /health  -> 200 {"status":"ok"}
POST /decide -> one event JSON -> one response; every ApiError maps to
its status with body {"error": "<CODE>"} (problem statement §8.4).
Run with exactly one worker: uvicorn nightwatch.app:app --workers 1
"""
from __future__ import annotations

from typing import Any

import orjson
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from nightwatch.respond import error
from nightwatch.session import Sequencer
from nightwatch.validate import MALFORMED_JSON, ApiError

app = FastAPI(title="Night Watch")
sequencer = Sequencer()


@app.get("/health")
def health() -> dict[str, str]:
    """Grader readiness check (plan §14): {"status":"ok"}."""
    ...


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Parse -> validate -> sequencer.submit; map ApiError to {"error": code}."""
    ...


def parse_body(raw: bytes) -> dict[str, Any]:
    """orjson parse; not JSON or not an object -> ApiError(400, MALFORMED_JSON)."""
    ...
