"""Settings > Repositories (S21). The founder registers outside repositories; ai-org is seeded.

A deploy key is stored as a *path* only. The API container cannot see host files, so it checks
the path's location rules; the worker checks the file itself (owner, mode 600, no link) at every
use. Only ai-org may deploy itself (D-055). Every save is audited.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import current_session
from app.config import get_settings
from app.db.models import AuditLog, Repo
from app.db.session import get_db
from app.engineering import repos
from app.engineering.repos import AI_ORG_ID

router = APIRouter(prefix="/api", tags=["repos"], dependencies=[Depends(current_session)])

Cmd = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class RepoOut(BaseModel):
    id: str
    name: str
    remote_url: str
    deploy_key_path: str | None
    default_branch: str
    install_cmd: str
    lint_cmd: str
    test_cmd: str
    merge_mode: Literal["pr", "local-merge"]
    deploy_hook: bool
    enabled: bool
    is_ai_org: bool
    updated_at: datetime


class RepoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    remote_url: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    deploy_key_path: Cmd | None = None
    default_branch: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ] = "main"
    install_cmd: Cmd = ""
    lint_cmd: Cmd = ""
    test_cmd: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    merge_mode: Literal["pr", "local-merge"] = "pr"
    deploy_hook: bool = False
    enabled: bool = Field(default=True)


def _out(row: Repo) -> RepoOut:
    return RepoOut(
        id=row.id,
        name=row.name,
        remote_url=row.remote_url,
        deploy_key_path=row.deploy_key_path,
        default_branch=row.default_branch,
        install_cmd=row.install_cmd,
        lint_cmd=row.lint_cmd,
        test_cmd=row.test_cmd,
        merge_mode=row.merge_mode,  # type: ignore[arg-type]  # DB CHECK keeps it to the two
        deploy_hook=row.deploy_hook,
        enabled=row.enabled,
        is_ai_org=row.id == AI_ORG_ID,
        updated_at=row.updated_at,
    )


def _check(body: RepoIn, row: Repo | None) -> None:
    """422 with a short reason. Only ai-org deploys itself and is merged locally (an outside
    repository only gets a PR); a local path remote is kept only where it is already stored
    (ai-org), so a new repository is an SSH or HTTPS remote."""
    is_ai_org = row is not None and row.id == AI_ORG_ID
    try:
        if body.deploy_hook and not is_ai_org:
            raise repos.RepoError("only ai-org can deploy itself")
        kind = repos.remote_kind(body.remote_url)
        if kind == "local" and (row is None or row.remote_url != body.remote_url):
            raise repos.RepoError("a new remote must be ssh:// , user@host:path or https://")
        repos.check_spec(
            repo_id=row.id if row is not None else None,
            name=body.name,
            remote_url=body.remote_url,
            deploy_key_path=body.deploy_key_path or None,
            default_branch=body.default_branch,
            merge_mode=body.merge_mode,
            deploy_hook=body.deploy_hook,
            workspaces_dir=get_settings().workspaces_dir,
            key_file=False,
        )
    except repos.RepoError as e:
        raise HTTPException(422, str(e)) from None


def _apply(row: Repo, body: RepoIn) -> None:
    row.name = body.name
    row.remote_url = body.remote_url
    row.deploy_key_path = body.deploy_key_path or None
    row.default_branch = body.default_branch
    row.install_cmd = body.install_cmd
    row.lint_cmd = body.lint_cmd
    row.test_cmd = body.test_cmd
    row.merge_mode = body.merge_mode
    row.deploy_hook = body.deploy_hook
    row.enabled = body.enabled
    row.updated_at = datetime.now(UTC)


def _save(db: Session, row: Repo, action: str, actor: str) -> RepoOut:
    db.add(
        AuditLog(
            actor=actor,
            action=action,
            detail={
                "repo": row.id,
                "name": row.name,
                "merge_mode": row.merge_mode,
                "deploy_hook": row.deploy_hook,
                "enabled": row.enabled,
                "has_key": row.deploy_key_path is not None,
            },
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "a repository with that name already exists") from None
    db.refresh(row)
    return _out(row)


@router.get("/repos", response_model=list[RepoOut])
def list_repos(db: Session = Depends(get_db)) -> list[RepoOut]:
    return [_out(r) for r in db.scalars(select(Repo).order_by(Repo.name))]


@router.post("/repos", response_model=RepoOut, status_code=201)
def create_repo(
    body: RepoIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> RepoOut:
    _check(body, None)
    row = Repo()
    _apply(row, body)
    db.add(row)
    return _save(db, row, "repo.create", session["email"])


@router.put("/repos/{repo_id}", response_model=RepoOut)
def update_repo(
    repo_id: str,
    body: RepoIn,
    session: dict[str, str] = Depends(current_session),
    db: Session = Depends(get_db),
) -> RepoOut:
    row = db.get(Repo, repo_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "No such repository")
    _check(body, row)
    _apply(row, body)
    return _save(db, row, "repo.update", session["email"])
