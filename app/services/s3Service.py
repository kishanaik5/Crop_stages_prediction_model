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
import uuid
import boto3
from fastapi import UploadFile, HTTPException

from config import get_settings

settings = get_settings()


class S3Service:
    def __init__(
            self,
            aws_access_key_id: str = settings.aws_access_key_id,
            aws_secret_access_key: str = settings.aws_secret_access_key,
            region_name: str = settings.region_name,
            bucket_name: str = settings.s3_bucket_name
    ):

        if not aws_access_key_id or not aws_secret_access_key:
            self.s3_client = boto3.client(
                "s3",
                region_name=region_name
            )
        else:
            self.s3_client = boto3.client(
                "s3",
                region_name=region_name,
                aws_access_key_id=aws_access_key_id,
                aws_secret_access_key=aws_secret_access_key,
            )

        self.bucket_name = bucket_name
        self.region_name = region_name

    async def upload_file(self, file: UploadFile,  prefix: str = "images/") -> str:
        extension = file.filename.split(".")[-1]
        unique_filename = f"{uuid.uuid4()}.{extension}"
        object_key = f"{prefix.rstrip('/')}/{unique_filename}"

        file_content = await file.read()

        try:
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=object_key,
                Body=file_content,
                ContentType=file.content_type
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to upload to S3: {str(e)}")

        return f"https://{self.bucket_name}.s3.{self.region_name}.amazonaws.com/{object_key}"

    async def upload_image_from_memory(self, image, object_key: str, content_type: str = "image/png") -> str:
        """
        Upload a PIL Image object directly to S3 without writing to disk.
        
        Args:
            image: PIL Image object
            object_key: S3 object key (path) for the image
            content_type: MIME type of the image
            
        Returns:
            Public S3 URL of the uploaded image
        """
        from io import BytesIO
        
        # Convert PIL Image to bytes
        buffer = BytesIO()
        image.save(buffer, format='PNG')
        buffer.seek(0)
        image_bytes = buffer.read()
        
        try:
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=object_key,
                Body=image_bytes,
                ContentType=content_type
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to upload image to S3: {str(e)}")
        
        return f"https://{self.bucket_name}.s3.{self.region_name}.amazonaws.com/{object_key}"

    async def upload_csv_from_memory(self, csv_string: str, object_key: str) -> str:
        """
        Uploads an in-memory CSV string to S3.
        """
        try:
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=object_key,
                Body=csv_string.encode("utf-8"),
                ContentType="text/csv"
            )
        except Exception as e:
            from fastapi import HTTPException
            raise HTTPException(status_code=500, detail=f"Failed to upload CSV to S3: {str(e)}")
        
        return f"https://{self.bucket_name}.s3.{self.region_name}.amazonaws.com/{object_key}"

    async def download_csv_as_string(self, object_key: str) -> str | None:
        """
        Downloads a CSV file from S3 and returns it as a string.
        Returns None if the file does not exist.
        """
        import botocore
        try:
            response = self.s3_client.get_object(Bucket=self.bucket_name, Key=object_key)
            return response['Body'].read().decode('utf-8')
        except botocore.exceptions.ClientError as e:
            if e.response['Error']['Code'] == 'NoSuchKey':
                return None
            raise

__all__ = ["S3Service"]
