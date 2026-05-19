from pydantic import BaseModel

from .generateApiKeyModels import *
from .healthCheckModels import *
from .predictionModels import *


class ListResponse[ModelType: BaseModel](BaseModel):
    items: list[ModelType]
    count: int


class StatusResponse(BaseModel):
    status: str = "ok"
