import asyncio
import io
import csv
import uuid
from datetime import datetime , timedelta
from fastapi import BackgroundTasks
from config import get_engine, get_settings
from services.agromonitoringService import AgromonitoringService
from services.s3Service import S3Service
from managers.predictionManager import PredictionManager
from managers.farmManager import FarmManager
from services.vegetationEngineService import VegetationIntelligenceEngine
import pandas as pd
from utils.logger import get_custom_logger
import tracemalloc

logger = get_custom_logger(__name__)

settings = get_settings()
engine = get_engine(settings.name)

prediction_manager = PredictionManager(engine)
farm_manager = FarmManager(engine)
agro_service = AgromonitoringService()
s3_service = S3Service()

class PredictionService:
    @staticmethod
    async def process_prediction_job(job_id: str, user_uid: str, farm_id: str, n_years: int):
        tracemalloc.start()
        try:
            # Fetch farm to get agromonitoring_id
            start_time = datetime.now()
            logger.info(f"[User: {user_uid}] [Job: {job_id}] Starting prediction job execution. Start time: {start_time}")
            async with farm_manager.session_factory() as session:
                farm = await farm_manager.fetch_one(
                    filters={"uid": farm_id, "user_uid": user_uid},
                    session=session,
                )
            if not farm or not farm.agromonitoring_id:
                logger.error(f"[User: {user_uid}] [Job: {job_id}] Farm not found or missing Agromonitoring polygon ID")
                raise ValueError("Farm not found or missing Agromonitoring polygon ID")
            
            # Check if CSV already exists on S3
            object_key = f"predictions/{user_uid}/{farm_id}/data.csv"
            existing_csv_str = await s3_service.download_csv_as_string(object_key)
            
            # Fetch data for n_years
            end_date = datetime.now()
            
            csv_fieldnames = [
                "timestamp", "date", "image_type", "cloud_coverage",
                "dswi_mean", "evi2_mean", "evi_mean", "ndvi_mean", "ndwi_mean", "nri_mean"
            ]
            csv_buffer = io.StringIO()
            writer = csv.DictWriter(csv_buffer, fieldnames=csv_fieldnames, extrasaction='ignore')
            
            csv_data_list = []
            
            incremental = False
            if existing_csv_str:
                csv_reader = csv.DictReader(io.StringIO(existing_csv_str))
                existing_data = list(csv_reader)
                if existing_data:
                    first_timestamp = int(existing_data[0]['timestamp'])
                    
                    try:
                        req_start_date = end_date.replace(year=end_date.year - n_years)
                    except ValueError:
                        req_start_date = end_date.replace(year=end_date.year - n_years, day=28)
                    req_start_ts = int(req_start_date.timestamp())
                    
                    # If the requested history goes more than 30 days further back than our existing CSV has, do a full fetch
                    if req_start_ts < (first_timestamp - 30*86400):
                        logger.info(f"[User: {user_uid}] [Job: {job_id}] Existing CSV history is too short for requested {n_years} years. Re-fetching entirely.")
                        existing_data = [] # Reset it to trigger batch fetch
                    else:
                        incremental = True
            
            if incremental:
                logger.info(f"[User: {user_uid}] [Job: {job_id}] Existing CSV found and sufficient. Updating with incremental data.")
                
                # Write back existing data to buffer
                writer.writeheader()
                for row in existing_data:
                    writer.writerow(row)
                
                last_timestamp = int(existing_data[-1]['timestamp'])
                start_ts = last_timestamp + 1
                end_ts = int(end_date.timestamp())
                
                if start_ts < end_ts:
                    logger.info(f"[User: {user_uid}] [Job: {job_id}] Fetching incremental satellite imagery from {start_ts} to {end_ts}")
                    incremental_images = await agro_service.get_satellite_imagery_with_stats(
                        farm.agromonitoring_id, start=start_ts, end=end_ts
                    )
                    
                    if incremental_images:
                        incremental_images.sort(key=lambda x: x.get("timestamp", 0))
                        for row in incremental_images:
                            if not row.get("timestamp"):
                                continue
                            writer.writerow(row)
                            existing_data.append(row)
                            
                csv_data_list = existing_data
            else:
                logger.info(f"[User: {user_uid}] [Job: {job_id}] No existing CSV. Fetching data in 1-year batches for past {n_years} years.")
                writer.writeheader()
                
                for year_index in range(n_years):
                    b_start_date = end_date - timedelta(days=365 * (n_years - year_index))
                    b_end_date = end_date - timedelta(days=365 * (n_years - year_index - 1))
                    if year_index == n_years - 1:
                        b_end_date = end_date
                        
                    b_start_ts = int(b_start_date.timestamp())
                    b_end_ts = int(b_end_date.timestamp())
                    
                    logger.info(f"[User: {user_uid}] [Job: {job_id}] Fetching batch {year_index + 1}/{n_years}")
                    batch_images = await agro_service.get_satellite_imagery_with_stats(
                        farm.agromonitoring_id, start=b_start_ts, end=b_end_ts
                    )
                    
                    if batch_images:
                        batch_images.sort(key=lambda x: x.get("timestamp", 0))
                        for row in batch_images:
                            if not row.get("timestamp"):
                                continue
                            writer.writerow(row)
                            csv_data_list.append(row)
            
            csv_string = csv_buffer.getvalue()
            
            if not csv_data_list:
                logger.warning(f"[User: {user_uid}] [Job: {job_id}] Processed data resulted in an empty dataset")
                raise ValueError("Processed data resulted in an empty dataset")

            logger.info(f"[User: {user_uid}] [Job: {job_id}] Uploading generated/updated CSV data to S3")
            # Save to S3
            s3_url = await s3_service.upload_csv_from_memory(csv_string, object_key)
            
            # Run Engine
            logger.info(f"[User: {user_uid}] [Job: {job_id}] Initializing and running Vegetation Intelligence Engine")
            df = pd.read_csv(io.StringIO(csv_string))
            engine_inst = VegetationIntelligenceEngine(df)
            insight = engine_inst.generate_insight()
            
            # Update Job Status
            logger.info(f"[User: {user_uid}] [Job: {job_id}] Updating job status to success in DB")
            async with prediction_manager.session_factory() as session:
                await prediction_manager.update(
                    uid=job_id,
                    updates={"status": "success", "result": insight, "s3_csv_url": s3_url},
                    session=session
                )
                await session.commit()
            end_time = datetime.now()
            
            current_mem, peak_mem = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            logger.info(f"[Memory Profile - User: {user_uid} | Job: {job_id}] Current memory: {current_mem / (1024**2):.2f} MB; Peak memory: {peak_mem / (1024**2):.2f} MB")
            
            logger.info(f"[User: {user_uid}] [Job: {job_id}] Prediction job completed. Total time: {end_time - start_time}")
                
        except Exception as e:
            tracemalloc.stop()
            logger.error(f"[User: {user_uid}] [Job: {job_id}] Error in prediction job: {e}", exc_info=True)
            async with prediction_manager.session_factory() as session:
                await prediction_manager.update(
                    uid=job_id,
                    updates={"status": "failed", "result": {"error": str(e)}},
                    session=session
                )
                await session.commit()

__all__ = ["PredictionService"]
