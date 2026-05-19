from io import StringIO

import httpx
import pandas as pd
from fastapi import HTTPException


class S3FarmDataService:
    """
    Downloads satellite CSVs from the public S3 bucket.

    Primary path  : URL read from prediction_jobs.s3_csv_url (agro-monitoring stores it)
    Fallback path : {base_url}/{user_uid}/{farm_id}/data.csv
    """

    def __init__(self, base_url: str):
        self._base_url = base_url.rstrip("/")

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
