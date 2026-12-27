"""只暴露当前角色的长期记忆，写请求必须带回用户看到的版本号。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from companion.character_cards.models import CharacterCardStoreError
from companion.core.api.dependencies import PersonalMemoryDependency
from companion.core.api.schemas.personal_memory import MemoryChange
from companion.personal_memory.service import (
    MemoryConflict,
    MemoryInputError,
    MemoryUnavailable,
)

router = APIRouter(prefix="/api/personal-memory", tags=["personal-memory"])


def _snapshot(
    dependencies: PersonalMemoryDependency,
    response: Response,
    pending_only: bool,
    change: MemoryChange | None = None,
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    try:
        card = dependencies.active_card().meta
        memory = dependencies.memory
        if change:
            if change.card_id != card.card_id:
                raise MemoryConflict
            if change.action == "check_in":
                if not pending_only:
                    raise MemoryInputError("请在聊天窗口查看。")
                offer = memory.claim_care(card.card_id, change.revision)
                return {
                    **memory.snapshot(card.card_id, pending_only=True),
                    "card_name": card.name,
                    "care": offer,
                }
            memory.change(
                card.card_id,
                change.revision,
                change.action,
                id=change.id,
                text=change.text,
                enabled=change.enabled,
                details=change.details,
            )
        return {**memory.snapshot(card.card_id, pending_only=pending_only), "card_name": card.name}
    except MemoryInputError as exc:
        raise HTTPException(400, str(exc)) from None
    except MemoryConflict:
        raise HTTPException(409, "记忆或当前角色已变化，请重新查看后再操作。") from None
    except (MemoryUnavailable, CharacterCardStoreError, OSError):
        raise HTTPException(503, "暂时无法读取或保存本地记忆。") from None


@router.get("")
def list_memory(
    dependencies: PersonalMemoryDependency, response: Response, pending_only: bool = False
) -> dict:
    return _snapshot(dependencies, response, pending_only)


@router.post("")
def change_memory(
    change: MemoryChange,
    dependencies: PersonalMemoryDependency,
    response: Response,
    pending_only: bool = False,
) -> dict:
    return _snapshot(dependencies, response, pending_only, change)
