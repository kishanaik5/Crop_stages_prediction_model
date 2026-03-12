import sqlalchemy as db
from SharedBackend.managers import BaseSchema, GenericManager


class FarmSchema(BaseSchema):
    __tablename__ = "farms"

    user_uid = db.Column(db.String(255), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=False)
    # ID returned by Agromonitoring API (e.g., "5aaa8052cbb8ea0001000335")
    agromonitoring_id = db.Column(db.String(255), nullable=True, unique=True)
    # Storing coordinates as JSON
    coordinates = db.Column(db.JSON, nullable=False)
    # Storing center as JSON [lng, lat]
    center = db.Column(db.JSON, nullable=True)
    area = db.Column(db.Float, nullable=True)

    unit = db.Column(db.String(50), default="acres", nullable=False)
    crop = db.Column(db.String(255), nullable=True)
    growth_stage = db.Column(db.String(255), nullable=True)
    irrigation_method = db.Column(db.String(255), nullable=True)
    sowing_date = db.Column(db.String(50), nullable=True)  # Keeping as String for flexibility
    soil_type = db.Column(db.String(255), nullable=True)

    # address
    address = db.Column(db.String(255), nullable=True)
    city = db.Column(db.String(255), nullable=True)
    district = db.Column(db.String(255), nullable=True)
    pincode = db.Column(db.String(255), nullable=True)
    state = db.Column(db.String(255), nullable=True)
    country = db.Column(db.String(255), nullable=True)

    is_deleted = db.Column(db.Boolean, default=False, nullable=False)

    is_active = db.Column(db.Boolean, default=False, nullable=False)
    meta = db.Column(db.JSON, nullable=True)
class FarmManager(GenericManager[FarmSchema]):
    """
    Manager for handling Farm/Polygon database operations.
    """
    
    @classmethod
    async def _operator_filter(
        cls,
        filters,
        col,
        *,
        aggregate="$and",
    ):
        """ Override operator filter to handle sowing_date string-to-date casting. """
        if col.key == "sowing_date":
            # Cast the string column to DATE type for comparison
            col = db.func.cast(col, db.Date)
        
        # Call the parent method with the potentially modified column
        return await super()._operator_filter(filters, col, aggregate=aggregate)


__all__ = ["FarmSchema", "FarmManager"]