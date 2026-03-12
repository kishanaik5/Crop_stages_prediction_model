from typing import Any, Dict
import httpx
from fastapi import HTTPException
from logging import getLogger
from config import get_settings
from models import VerifyConsumeRequest, AllowFarmCreationRequest
from config import get_engine


settings = get_settings()
engine = get_engine(settings.name)

logger = getLogger(__name__)


class SubscriptionService:
    def __init__(self):
        self.x_api_key = settings.subscription_api_key
        self.base_url = settings.subscription_base_url.rstrip("/")
        self.consume_url = self.base_url
        self.headers = {"x-api-key": self.x_api_key, "Content-Type": "application/json"}

    async def _make_async_request(
        self,
        method: str,
        endpoint: str,
        json: Dict[str, Any] = None,
        headers: Dict[str, str] = None,
        params: Dict[str, Any] = None,
    ) -> Dict[str, Any]:
        url = f"{self.consume_url}{endpoint}"
        req_headers = self.headers.copy()
        if headers:
            req_headers.update(headers)
        async with httpx.AsyncClient() as client:
            try:
                response = await client.request(
                    method, url, json=json, headers=req_headers, params=params
                )
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                logger.error(f"HTTP error occurred: {e.response.text}")
                raise HTTPException(
                    status_code=e.response.status_code,
                    detail=f"Subscription API Error: {e.response.text}",
                )
            except httpx.RequestError as e:
                logger.error(f"Request error occurred: {str(e)}")
                raise HTTPException(
                    status_code=500,
                    detail=f"Subscription API connection failed: {str(e)}",
                )

    async def verify_subscription(self, user_uid: str, subscription_id: str) -> bool:
        response = await self._make_async_request(
            "POST", "/subscriptions/active", headers={"x-upid": user_uid}
        )
        items = response.get("items", [])
        print(subscription_id)
        if not items:
            raise HTTPException(status_code=404, detail="Subscription not found")
        subscription = items[0]
        if subscription.get("subscription_status") == "CANCELLED":
            raise HTTPException(status_code=400, detail="Subscription is cancelled")
        return True
        # subscriptions/farms/allow?subscription_id=asd&new_farm_acres=123

    async def allow_farm_creation(
        self, payload: AllowFarmCreationRequest, user_uid: str
    ) -> bool:
        response = await self._make_async_request(
            "POST",
            "/subscriptions/farms/allow",
            params={
                "subscription_id": payload.subscription_id,
                "new_farm_acres": payload.new_farm_acres,
            },
            headers={"x-upid": user_uid},
        )
        return response.get("allowed")

    async def verify_usage(
        self, payload: VerifyConsumeRequest, user_uid: str
    ) -> Dict[str, Any]:
        return await self._make_async_request(
            "POST", "/usage/consume/verify", json=payload, headers={"x-upid": user_uid}
        )

    async def confirm_usage(
        self, payload: VerifyConsumeRequest, user_uid: str
    ) -> Dict[str, Any]:
        return await self._make_async_request(
            "POST", "/usage/consume/confirm", json=payload, headers={"x-upid": user_uid}
        )

    async def rollback_usage(
        self, payload: VerifyConsumeRequest, user_uid: str
    ) -> Dict[str, Any]:
        return await self._make_async_request(
            "POST",
            "/usage/consume/rollback",
            json=payload,
            headers={"x-upid": user_uid},
        )
