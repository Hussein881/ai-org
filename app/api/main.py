import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import (
    activity,
    admin,
    approvals,
    auth,
    briefings,
    chat,
    deliberations,
    departments,
    messages,
    policies,
    repos,
    roles,
    system,
    tasks,
    usage,
    workspace,
)
from app.api import settings as settings_api
from app.config import get_settings
from app.db.session import engine
from app.org import constitution, prompts
from app.org.seed import seed_roles
from app.workers import echo

log = logging.getLogger("aiorg")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    with Session(engine()) as db:
        n = seed_roles(db, settings.roles_dir)
        constitution.load_file(db, settings.constitution_path)
        prompts.seed(db)
    log.info("seeded/updated %d roles", n)
    worker = asyncio.create_task(echo.loop()) if settings.worker_enabled else None
    yield
    if worker:
        worker.cancel()


app = FastAPI(title="AI Org", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(roles.router)
app.include_router(tasks.router)
app.include_router(usage.router)
app.include_router(admin.router)
app.include_router(briefings.router)
app.include_router(chat.router)
app.include_router(approvals.router)
app.include_router(messages.router)
app.include_router(policies.router)
app.include_router(departments.router)
app.include_router(system.router)
app.include_router(settings_api.router)
app.include_router(activity.router)
app.include_router(deliberations.router)
app.include_router(repos.router)
app.include_router(workspace.router)


@app.get("/api/health", tags=["ops"])
def health() -> dict[str, str]:
    with engine().connect() as c:
        c.execute(text("select 1"))
    return {"status": "ok"}


def mount_spa() -> None:
    dist = Path(get_settings().static_dir)
    if not (dist / "index.html").exists():
        return
    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404)
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")


mount_spa()
