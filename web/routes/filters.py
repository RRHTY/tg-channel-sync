"""过滤规则、预览和全局同步内容选择接口。"""
import asyncio
from typing import Literal
from pydantic import BaseModel
from pydantic import Field
from fastapi import Form
import database as db
from services.filter_rules import preview_filter_rule
from services.filter_rules import preview_filter_chain
from fastapi import APIRouter

router = APIRouter()


@router.get("/api/filter_rules")
async def get_filter_rules():
    return [
        {
            "id": row[0],
            "rule_type": row[1],
            "pattern": row[2],
            "replacement": row[3],
            "is_case_sensitive": row[4],
            "enabled": bool(row[5]),
            "position": row[6],
        }
        for row in await db.get_all_filter_rules()
    ]


@router.post("/api/filter_rules")
async def add_filter_rule(
    rule_type: str = Form(...),
    pattern: str = Form(...),
    replacement: str = Form(""),
    is_case_sensitive: int = Form(0),
):
    try:
        await db.add_filter_rule(rule_type, pattern, replacement, is_case_sensitive)
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    await db.add_sys_log("INFO", f"添加过滤规则 [{rule_type}]: {pattern}")
    return {"status": "success", "message": "过滤规则添加成功"}


class FilterPreview(BaseModel):
    rule_type: str = Field(max_length=20)
    pattern: str = Field(max_length=1000)
    replacement: str = Field(default="", max_length=1000)
    is_case_sensitive: int = 0
    text: str = Field(default="", max_length=4000)
    file_name: str = Field(default="", max_length=255)


class FilterRuleUpdate(BaseModel):
    rule_type: str | None = None
    pattern: str | None = None
    replacement: str | None = None
    is_case_sensitive: int | None = None
    enabled: bool | None = None


@router.patch('/api/filter_rules/{rule_id}')
async def update_filter_rule(rule_id: int, payload: FilterRuleUpdate):
    try:
        await db.update_filter_rule(rule_id, **payload.model_dump(exclude_none=True))
    except ValueError as exc:
        return {'status': 'error', 'message': str(exc)}
    return {'status': 'success', 'message': '过滤规则已更新'}


class FilterRuleMove(BaseModel):
    direction: Literal['up', 'down']


@router.post('/api/filter_rules/{rule_id}/move')
async def move_filter_rule(rule_id: int, payload: FilterRuleMove):
    try:
        await db.move_filter_rule(rule_id, payload.direction)
    except ValueError as exc:
        return {'status': 'error', 'message': str(exc)}
    return {'status': 'success'}


class FilterChainPreview(BaseModel):
    text: str = Field(default='', max_length=4000)
    file_name: str = Field(default='', max_length=255)


@router.post('/api/filter_rules/preview_chain')
async def preview_filter_chain_route(payload: FilterChainPreview):
    try:
        rules = await db.get_all_filter_rules()
        return await asyncio.to_thread(preview_filter_chain, rules, payload.text, payload.file_name)
    except ValueError as exc:
        return {'status': 'error', 'message': str(exc)}


@router.post("/api/filter_rules/preview")
async def preview_filter(payload: FilterPreview):
    try:
        result = await asyncio.to_thread(preview_filter_rule, payload.rule_type, payload.pattern, payload.replacement, payload.is_case_sensitive, payload.text, payload.file_name)
        return {"status": "success", **result}
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}


@router.delete("/api/filter_rules/{rule_id}")
async def delete_filter_rule(rule_id: int):
    await db.delete_filter_rule(rule_id)
    return {"status": "success", "message": "规则已删除"}


@router.get("/api/global_settings")
async def get_global_settings():
    return await db.get_all_settings()


@router.post("/api/global_settings")
async def update_global_settings(
    sync_text: str = Form("1"),
    sync_photo: str = Form("1"),
    sync_video: str = Form("1"),
    sync_document: str = Form("1"),
    sync_sticker: str = Form("1"),
    sync_gif: str = Form("1"),
    sync_audio: str = Form("1"),
    sync_voice: str = Form("1"),
):
    await db.update_settings(
        {
            "sync_text": sync_text,
            "sync_photo": sync_photo,
            "sync_video": sync_video,
            "sync_document": sync_document,
            "sync_sticker": sync_sticker,
            "sync_gif": sync_gif,
            "sync_audio": sync_audio,
            "sync_voice": sync_voice,
        }
    )
    await db.add_sys_log("INFO", "全局消息过滤配置已保存")
    return {"status": "success", "message": "全局消息过滤配置已保存"}
