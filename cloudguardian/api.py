"""Local FastAPI dashboard backend. No write endpoints for Kubernetes."""
import asyncio
import json
import os
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from .service import scan
from . import __version__

app = FastAPI(title="CloudGuardian", version=__version__,
              description="Read-only Kubernetes resource rightsizing and agent investigation.")

def allowed(source):
    if source not in ("demo", "live"):
        raise HTTPException(400, "Unknown source.")
    if source == "live" and os.getenv("CG_ENABLE_LIVE") != "1":
        raise HTTPException(403, "Live web scanning is disabled. Set CG_ENABLE_LIVE=1 and restart locally.")

@app.get("/api/health")
def health():
    return {"status": "ok", "live_enabled": os.getenv("CG_ENABLE_LIVE") == "1",
            "ollama_enabled": os.getenv("CG_ENABLE_OLLAMA") == "1"}

@app.get("/api/scan")
def get_scan(source: str = "demo"):
    allowed(source)
    try:
        return scan(source)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc

class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    source: str = "demo"

class InvestigationRequest(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    source: str = "demo"
    planner: str = "scripted"

def check_investigation(request):
    allowed(request.source)
    if request.planner not in ("scripted", "ollama"):
        raise HTTPException(400, "Unknown planner.")
    if request.planner == "scripted" and request.source != "demo":
        raise HTTPException(400, "Scripted workflow uses synthetic metrics only.")
    if request.planner == "ollama" and os.getenv("CG_ENABLE_OLLAMA") != "1":
        raise HTTPException(403, "Local Ollama analysis is disabled. Set CG_ENABLE_OLLAMA=1 and restart.")

@app.post("/api/ask")
async def post_ask(request: AskRequest):
    # Backward compatibility with the v0.1 endpoint; now executes the agent graph.
    return await post_investigate(InvestigationRequest(goal=request.question, source=request.source, planner="ollama"))

@app.post("/api/investigate")
async def post_investigate(request: InvestigationRequest):
    check_investigation(request)
    try:
        from .agent import investigate_async
        return await investigate_async(request.goal, request.source, request.planner)
    except Exception as exc:
        raise HTTPException(503, str(exc)[:600]) from exc

@app.post("/api/investigate/stream")
async def stream_investigation(request: InvestigationRequest):
    check_investigation(request)
    from .agent import investigate_async

    async def events():
        queue = asyncio.Queue()
        async def run():
            try:
                result = await investigate_async(request.goal, request.source, request.planner,
                                                 on_event=queue.put_nowait)
                await queue.put({"type": "final", "result": result})
            except Exception as exc:
                await queue.put({"type": "error", "message": str(exc)[:600]})
            finally:
                await queue.put(None)
        task = asyncio.create_task(run())
        try:
            while True:
                record = await queue.get()
                if record is None:
                    break
                yield json.dumps(record) + "\n"
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

app.mount("/", StaticFiles(directory=Path(__file__).parent / "web", html=True), name="dashboard")
