"""本机轮次模型选择。下载源、文件路径和分类参数均不接受外部指定。"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict

from companion.core.api.dependencies import ContainerDependency

router = APIRouter(prefix="/api/settings/turn-detection", tags=["turn-detection"])


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: Literal["smart_turn", "voxturn"]
    download: bool = False


@router.get("")
def status(container: ContainerDependency, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return container.realtime_input_runtime_owner.turn_detection.status()


@router.post("")
def select(request: Selection, container: ContainerDependency, response: Response) -> dict:
    service = container.realtime_input_runtime_owner.turn_detection
    response.headers["Cache-Control"] = "no-store"
    try:
        service.select(request.model, download=request.download)
    except ValueError:
        raise HTTPException(400, "此设备或所选模型不支持这项操作。") from None
    except (RuntimeError, OSError):
        raise HTTPException(503, "无法切换本机轮次模型，请重试。") from None
    return service.status()
