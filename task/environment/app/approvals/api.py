"""HTTP API. See README.md for the contract."""
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from approvals import service

app = FastAPI(title="approvals")


class NewApproval(BaseModel):
    tool: str
    args: dict[str, Any]
    summary: str
    ttl_seconds: float = 900


class Edit(BaseModel):
    args: dict[str, Any]


class Decision(BaseModel):
    hash: str
    reason: str = ""


def user(x_user: str = Header()) -> str:
    return x_user


def lead(x_user: str = Header(), x_role: str = Header("")) -> str:
    if x_role != "oncall-lead":
        raise HTTPException(403, "only the on-call lead can decide")
    return x_user


@app.exception_handler(service.NotFound)
def not_found(request: Request, error: service.NotFound) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 404)


@app.exception_handler(service.Conflict)
def conflict(request: Request, error: service.Conflict) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 409)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.post("/approvals", status_code=201)
def create(body: NewApproval, who: str = Depends(user)) -> dict:
    return service.create(body.tool, body.args, body.summary, who, body.ttl_seconds)


@app.get("/approvals/{approval_id}")
def get(approval_id: int) -> dict:
    return service.get(approval_id)


@app.put("/approvals/{approval_id}")
def edit(approval_id: int, body: Edit, who: str = Depends(user)) -> dict:
    return service.edit(approval_id, body.args)


@app.post("/approvals/{approval_id}/approve")
def approve(approval_id: int, body: Decision, who: str = Depends(lead)) -> dict:
    return service.approve(approval_id, who, body.hash, body.reason)


@app.post("/approvals/{approval_id}/reject")
def reject(approval_id: int, body: Decision, who: str = Depends(lead)) -> dict:
    return service.reject(approval_id, who, body.hash, body.reason)
