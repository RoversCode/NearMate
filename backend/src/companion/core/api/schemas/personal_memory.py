"""两个界面共用的长期记忆修改请求。"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MemoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    card_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    action: Literal[
        "add",
        "edit",
        "delete",
        "clear",
        "confirm",
        "dismiss",
        "recall",
        "suggestions",
        "semantic",
        "online",
        "reminder_sync",
        "consolidation",
        "proactive",
        "analyze",
        "consolidate",
        "pin",
        "follow_up",
        "check_in",
    ]
    id: str | None = Field(default=None, min_length=1)
    text: str | None = None
    enabled: bool | None = None
    confirmed: bool | None = None
    details: dict[str, object] | None = None

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        supplied = self.model_fields_set - {"card_id", "revision", "action"}
        expected = {
            "add": {"text"},
            "edit": {"text", "id"},
            "delete": {"id"},
            "dismiss": {"id"},
            "confirm": {"id", "text"} if "text" in supplied else {"id"},
            "clear": {"confirmed"},
            "recall": {"enabled"},
            "semantic": {"enabled"},
            "suggestions": {"enabled"},
            "online": {"enabled"},
            "reminder_sync": {"enabled"},
            "consolidation": {"enabled"},
            "proactive": {"enabled"},
            "pin": {"enabled", "id"},
            "follow_up": {"enabled", "id"},
            "analyze": set(),
            "consolidate": set(),
            "check_in": set(),
        }[self.action]
        if self.action in {"add", "edit", "confirm"} and "details" in supplied:
            expected.add("details")
        if supplied != expected or any(getattr(self, k) is None for k in expected):
            raise ValueError("请检查本次记忆操作的参数。")
        if self.action == "clear" and self.confirmed is not True:
            raise ValueError("请先确认清空这位角色的所有长期记忆。")
        return self
