from pydantic import BaseModel , Field

class VerifyConsumeRequest(BaseModel):
    action: str
    subscription_id: str
    quantity: float = Field(default=1.0, ge=0)


class AllowFarmCreationRequest(BaseModel):
    subscription_id: str
    new_farm_acres: float


__all__ = ["VerifyConsumeRequest" , "AllowFarmCreationRequest"]