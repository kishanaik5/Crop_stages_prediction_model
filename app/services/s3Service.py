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