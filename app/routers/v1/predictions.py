from fastapi import APIRouter, Request, BackgroundTasks, HTTPException ,Depends ,Query
from datetime import datetime
from config import get_engine, get_settings
from typing import List, Dict, Any
from managers.predictionManager import PredictionManager , PredictionJobSchema
from models.predictionModels import PredictionRequest
from services import PredictionService , AgromonitoringService
from utils.logger import get_custom_logger
import utils.functions as F
import utils.dependencies as D
import tracemalloc

logger = get_custom_logger(__name__)

router = APIRouter(prefix="/predictions", tags = ["Predictions"])
settings = get_settings()
engine = get_engine(settings.name)

prediction_manager = PredictionManager(engine)



@router.post("")
async def create_or_get_prediction(payload: PredictionRequest, request: Request, background_tasks: BackgroundTasks):
    logger.info(f"[User: {payload.user_uid}] Received prediction request for farm: {payload.farm_id}")
    
    # Check if a recent or processing prediction exists
    async with prediction_manager.session_factory() as session:
        records = await prediction_manager.fetch_all(
            filters={"farm_id": payload.farm_id, "user_uid": payload.user_uid},
            session=session
        )
    
    if records:
        processing_records = [r for r in records.items if r.status == "processing"]
        if processing_records:
            logger.info(f"[User: {payload.user_uid}] Prediction already processing for farm: {payload.farm_id}")
            return {"status": "processing", "message": "Prediction is currently being processed."}
        
        success_records = [r for r in records.items if r.status == "success"]
        if success_records:
            # Return the latest success record.
            latest = success_records[-1]
            # Check if this prediction was done within the last 7 days
            timestamp = getattr(latest, "updated_at", getattr(latest, "created_at", None))
            print(timestamp)
            recent_enough = False
            
            if timestamp:
                from datetime import timezone, timedelta
                if timestamp.tzinfo:
                    now = datetime.now(timezone.utc)
                else:
                    now = datetime.now()
                if now - timestamp < timedelta(days=7):
                    recent_enough = True
            else:
                # If we don't have a timestamp, assume it's valid to prevent spam
                recent_enough = True
                
            if recent_enough:
                logger.info(f"[User: {payload.user_uid}] Returning cached successful prediction for farm: {payload.farm_id} (within 7 days)")
                return {"status": "success", "result": latest.result, "s3_csv_url": latest.s3_csv_url}
            else:
                logger.info(f"[User: {payload.user_uid}] Cached prediction is older than 7 days, regenerating for farm: {payload.farm_id}")
            
    # Start a new one
    logger.info(f"[User: {payload.user_uid}] Creating new prediction job for farm: {payload.farm_id}")
    async with prediction_manager.session_factory() as session:
        new_job = PredictionJobSchema(user_uid=payload.user_uid, farm_id=payload.farm_id, status="processing")
        session.add(new_job)
        await session.commit()
        await session.refresh(new_job)
        job_id = new_job.uid
        
    logger.info(f"[User: {payload.user_uid}] Dispatched background job: {job_id} for farm: {payload.farm_id}")
    background_tasks.add_task(PredictionService.process_prediction_job, job_id, payload.user_uid, payload.farm_id, payload.n_years)
    
    return {"status": "processing", "message": "Prediction job started.", "job_id": job_id}

@router.get('/test' , include_in_schema=False)
async def test(polygon_id :str , start_date : str , end_date : str ):
    tracemalloc.start()
    
    agro = AgromonitoringService()
    start_time = datetime.now()
    logger.info(f"start_time {start_time}")
    res = await agro.get_satellite_imagery_with_stats(polygon_id , F.date_to_unix(start_date) , F.date_to_unix(end_date))
    end_time = datetime.now()
    logger.info(f"end_time {end_time}")
    logger.info(f"diff {end_time - start_time}")
    
    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    
    # 1 MiB = 1024 * 1024 bytes
    logger.info(f"[Memory Profile] Current memory: {current_mem / (1024**2):.2f} MB; Peak memory: {peak_mem / (1024**2):.2f} MB")
    
    return res

@router.get('')
async def get_all_prediction_jobs(user_uid : str , farm_id : str,
    limit: int = Query(default=10),
    offset: int = Query(default=0),
    filters: Dict[str, Any] = Depends(D.filtering_dependency),
    sorts: List[str] = Depends(D.sorting_dependency)):
    
    async with prediction_manager.session_factory() as session:
        filters.update({"user_uid": user_uid , "farm_id" : farm_id})
        job = await prediction_manager.fetch_all(
            filters=filters,
            session=session,
            limit = limit,
            offset = offset,
            sorts = sorts
        )
    return job.model_dump()
    
