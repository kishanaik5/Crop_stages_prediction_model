from pydantic import BaseModel
    
class PredictionRequest(BaseModel):
    user_uid: str
    farm_id: str
    n_years: int = 3


__all__ = ["PredictionRequest"]