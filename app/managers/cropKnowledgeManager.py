import sqlalchemy as db

from SharedBackend.managers import BaseSchema, GenericManager


class CropStageKnowledgeSchema(BaseSchema):
    """
    Hierarchy: crop → main_stage → sub_stage (with day window)

    Pest/disease columns store plain text exactly as returned by Gemini or
    imported from the crop knowledge CSV.  Structured parsing into the API
    response shape happens at the service/router layer.
    """
    __tablename__ = "crop_stage_knowledge"

    crop_name      = db.Column(db.String(100), nullable=False, index=True)
    main_stage     = db.Column(db.String(200), nullable=False)
    sub_stage_name = db.Column(db.String(200), nullable=False)
    start_day      = db.Column(db.Integer, nullable=False)
    end_day        = db.Column(db.Integer, nullable=False)

    susceptible_pests    = db.Column(db.Text, nullable=True)
    pest_risk_factors    = db.Column(db.Text, nullable=True)
    pest_management      = db.Column(db.Text, nullable=True)

    susceptible_diseases  = db.Column(db.Text, nullable=True)
    disease_risk_factors  = db.Column(db.Text, nullable=True)
    disease_management    = db.Column(db.Text, nullable=True)

    data_source = db.Column(db.String(10), nullable=False, server_default="llm")

    __table_args__ = (
        db.UniqueConstraint(
            "crop_name", "sub_stage_name", "start_day", "end_day",
            name="uq_crop_sub_stage_window",
        ),
        db.Index("idx_csk_crop_days", "crop_name", "start_day", "end_day"),
    )


class CropStageKnowledgeManager(GenericManager[CropStageKnowledgeSchema]):
    pass


__all__ = ["CropStageKnowledgeSchema", "CropStageKnowledgeManager"]
