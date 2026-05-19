import asyncio
import logging
from io import StringIO

import boto3
import httpx
import pandas as pd
from fastapi import HTTPException

logger = logging.getLogger(__name__)


class S3FarmDataService:
    """
    Downloads and uploads satellite CSVs from/to the public S3 bucket.

    Download path : {base_url}/{user_uid}/{farm_id}/data.csv
    Upload path   : s3://{bucket}/predictions/{user_uid}/{farm_id}/data.csv
    """

    def __init__(
        self,
        base_url: str,
        bucket_name: str = "",
        aws_access_key_id: str = "",
        aws_secret_access_key: str = "",
        aws_region: str = "ap-south-1",
    ):
        self._base_url            = base_url.rstrip("/")
        self._bucket              = bucket_name
        self._aws_access_key_id   = aws_access_key_id
        self._aws_secret_key      = aws_secret_access_key
        self._aws_region          = aws_region

    def build_url(self, user_uid: str, farm_id: str) -> str:
        return f"{self._base_url}/{user_uid}/{farm_id}/data.csv"

    async def fetch_from_url(self, url: str) -> pd.DataFrame:
        async with httpx.AsyncClient(timeout=30) as client:
            try:
                response = await client.get(url)
            except httpx.RequestError as e:
                raise HTTPException(status_code=502, detail=f"S3 request failed: {str(e)}")

        if response.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail=f"Satellite CSV not found at: {url}",
            )
        if response.status_code != 200:
            raise HTTPException(
                status_code=502,
                detail=f"S3 returned HTTP {response.status_code} for: {url}",
            )

        try:
            df = pd.read_csv(StringIO(response.text))
        except Exception as e:
            raise HTTPException(status_code=422, detail=f"Failed to parse satellite CSV: {str(e)}")

        if df.empty:
            raise HTTPException(status_code=422, detail=f"Satellite CSV is empty: {url}")

        return df

    async def upload_csv(self, csv_str: str, user_uid: str, farm_id: str) -> str:
        """
        Upload CSV string to S3 and return the public HTTPS URL.
        Runs boto3 (sync) in a thread pool to avoid blocking the event loop.
        """
        if not self._bucket or not self._aws_access_key_id:
            raise ValueError("S3 upload not configured — set S3_BUCKET_NAME and AWS credentials")

        s3_key = f"predictions/{user_uid}/{farm_id}/data.csv"

        def _upload():
            client = boto3.client(
                "s3",
                aws_access_key_id=self._aws_access_key_id,
                aws_secret_access_key=self._aws_secret_key,
                region_name=self._aws_region,
            )
            client.put_object(
                Bucket=self._bucket,
                Key=s3_key,
                Body=csv_str.encode("utf-8"),
                ContentType="text/csv",
            )

        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, _upload)

        public_url = f"https://{self._bucket}.s3.{self._aws_region}.amazonaws.com/{s3_key}"
        logger.info("Uploaded satellite CSV to %s", public_url)
        return public_url
