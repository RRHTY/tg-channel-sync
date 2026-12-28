"""补发永远通过原历史任务入口，限定来源、目标和账号。人工核对接口不发送消息。"""
from typing import Literal
from fastapi import APIRouter
from pydantic import BaseModel, Field, PrivateAttr

from storage import recovery
from services.topics import Topics, review_scope, MAX_TOPIC_ID
from sync_worker.runtime import sync_state
from sync_worker.runtime.control import run

router = APIRouter()


class DeliveryScope(BaseModel):
    source: int
    target: int
    owner: int
    source_topic_id: int = Field(default=0, ge=0, le=MAX_TOPIC_ID)
    target_topic_id: int = Field(default=0, ge=0, le=MAX_TOPIC_ID)

    @property
    def scope(self):
        return review_scope(self.source, self.target, self.owner, Topics(self.source_topic_id, self.target_topic_id))


class RetrySelection(DeliveryScope):
    ids: list[int] = Field(min_length=1)
    _json_source: tuple | None = PrivateAttr(default=None)


class Receipt(BaseModel):
    id: int
    status: Literal["sending", "unconfirmed"]
    stamp: str


class Resolution(DeliveryScope):
    items: list[Receipt] = Field(min_length=1)
    target_msg_id: int | None = Field(default=None, gt=0)


@router.get("/api/sync/review")
async def review():
    return {"status": "success", "items": await recovery.review_items()}


@router.post("/api/sync/review")
async def resolve(payload: Resolution):
    if sync_state["is_syncing"] or sync_state["mode"] in {"DIALOG", "PUBLIC"}:
        return {"status": "error", "message": "请等待当前任务结束"}
    if payload.target_msg_id and len(payload.items) != 1:
        return {"status": "error", "message": "请逐条确认目标消息 ID"}
    try:
        await recovery.resolve_items(payload.scope, payload.items, payload.target_msg_id)
        run.notify()
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    return {"status": "success"}
