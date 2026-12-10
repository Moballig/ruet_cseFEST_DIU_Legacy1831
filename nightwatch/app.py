"""FastAPI routes, JSON parse, error mapping (plan §2, §4).

GET /health  -> 200 {"status":"ok"}
POST /decide -> one event JSON -> one response; every ApiError maps to
its status with body {"error": "<CODE>"} (problem statement §8.4).
Run with exactly one worker: uvicorn nightwatch.app:app --workers 1
"""
from __future__ import annotations

from typing import Any

import orjson
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from nightwatch.respond import error
from nightwatch.session import Sequencer
from nightwatch.validate import MALFORMED_JSON, ApiError, validate_event

load_dotenv()

app = FastAPI(title="Night Watch")
sequencer = Sequencer()


@app.get("/health")
def health() -> dict[str, str]:
    """Grader readiness check (plan §14): {"status":"ok"}."""
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Parse, validate, sequence, evaluate, and return deterministic response."""
    try:
        event = parse_body(await request.body())
        validate_event(event)
        status, body = await sequencer.submit(event)
    except ApiError as exc:
        return JSONResponse(error(exc.code), status_code=exc.status)
    return JSONResponse(body, status_code=status)


def parse_body(raw: bytes) -> dict[str, Any]:
    """orjson parse; not JSON or not an object -> ApiError(400, MALFORMED_JSON)."""
    try:
        parsed = orjson.loads(raw)
    except orjson.JSONDecodeError as exc:
        raise ApiError(MALFORMED_JSON, 400) from exc
    if not isinstance(parsed, dict):
        raise ApiError(MALFORMED_JSON, 400)
    return parsed
