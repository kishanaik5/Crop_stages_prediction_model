import sqlalchemy as db
from SharedBackend.managers import GenericManager
from SharedBackend.managers import BaseSchema

class PredictionJobSchema(BaseSchema):
    __tablename__ = "prediction_jobs"

    user_uid = db.Column(db.String(255), nullable=False, index=True)
    farm_id = db.Column(db.String(255), nullable=False, index=True)
    
    # "processing", "success", "failed"
    status = db.Column(db.String(50), default="processing", nullable=False)
    
    # Store prediction output as JSON when done
    result = db.Column(db.JSON, nullable=True)
    
    # Store S3 URL of the CSV if needed
    s3_csv_url = db.Column(db.String(500), nullable=True)

    # Note: timestamps (created_at, updated_at) are likely included in BaseSchema
class PredictionManager(GenericManager[PredictionJobSchema]):
    """
    Manager for handling Prediction Job database operations.
    """
    pass

__all__ = ["PredictionManager"]
