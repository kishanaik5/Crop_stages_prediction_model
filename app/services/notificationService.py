import asyncio
import httpx
from typing import Optional, Dict, Any
from config import get_settings

settings = get_settings()


class NotificationService:
    def __init__(self):
        self.host = settings.kissan_sampurna_orc_url.rstrip("/")
        self.base_url = "/api/v1"
        self.timeout = 30.0  # seconds

        print("[NOTIFICATION SERVICE] Initialized")
        print(f"[NOTIFICATION SERVICE] Host: {self.host}")
        print(f"[NOTIFICATION SERVICE] Events URL: {self.events_url}")

    @property
    def events_url(self) -> str:
        return f"{self.host}{self.base_url}/notifications/events"

    # Payload Builder
    @staticmethod
    def construct_event_payload(
        event_name: str,
        user_id: str,
        data: Dict[str, Any],
        priority: int = 0,
        event_version: int = 1,
        event_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:

        print("[NOTIFICATION SERVICE] Constructing event payload")
        print(f"[NOTIFICATION SERVICE] Event: {event_name}")
        print(f"[NOTIFICATION SERVICE] User: {user_id}")
        print(f"[NOTIFICATION SERVICE] Priority: {priority}")

        payload = {
            "event_name": event_name,
            "event_version": event_version,
            "source_service": settings.name,
            "target": {
                "user_id": user_id,
            },
            "priority": priority,
            "data": data,
        }

        if event_id:
            print(f"[NOTIFICATION SERVICE] Using deterministic event_id: {event_id}")
            payload["event_id"] = event_id

        if trace_id:
            print(f"[NOTIFICATION SERVICE] Using trace_id: {trace_id}")
            payload["trace_id"] = trace_id

        print("[NOTIFICATION SERVICE] Payload constructed")

        return payload

    # Core HTTP Call
    async def _send(self, payload: Dict[str, Any]) -> Dict[str, Any]:

        print("[NOTIFICATION SERVICE] Sending event to orchestrator...")
        print(f"[NOTIFICATION SERVICE] POST {self.events_url}")

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(self.events_url, json=payload)

                print(f"[NOTIFICATION SERVICE] Response status: {response.status_code}")

                response.raise_for_status()

                print("[NOTIFICATION SERVICE] Event published successfully")

                return response.json()

        except httpx.HTTPStatusError as e:
            print("[NOTIFICATION SERVICE] HTTP error occurred")
            print(f"[NOTIFICATION SERVICE] Status: {e.response.status_code}")
            print(f"[NOTIFICATION SERVICE] Response: {e.response.text}")

            return {
                "success": False,
                "error": f"HTTP {e.response.status_code}",
                "detail": e.response.text,
            }

        except httpx.RequestError as e:
            print("[NOTIFICATION SERVICE] Connection error occurred")
            print(f"[NOTIFICATION SERVICE] Error: {str(e)}")

            return {
                "success": False,
                "error": "Connection error",
                "detail": str(e),
            }

    # Awaited Publish (Blocking)
    async def publish_event(
        self,
        event_name: str,
        user_id: str,
        data: Dict[str, Any],
        priority: int = 0,
        event_version: int = 1,
        event_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:

        print("[NOTIFICATION SERVICE] publish_event (awaited) called")

        payload = self.construct_event_payload(
            event_name=event_name,
            user_id=user_id,
            data=data,
            priority=priority,
            event_version=event_version,
            event_id=event_id,
            trace_id=trace_id,
        )

        result = await self._send(payload)

        print("[NOTIFICATION SERVICE] publish_event completed")

        return result

    # Fire & Forget (Non-Blocking)
    def publish_event_background(
        self,
        event_name: str,
        user_id: str,
        data: Dict[str, Any],
        priority: int = 0,
        event_version: int = 1,
        event_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> None:

        print("[NOTIFICATION SERVICE] publish_event_background called")

        payload = self.construct_event_payload(
            event_name=event_name,
            user_id=user_id,
            data=data,
            priority=priority,
            event_version=event_version,
            event_id=event_id,
            trace_id=trace_id,
        )

        print("[NOTIFICATION SERVICE] Scheduling background publish task")

        # Fire async task without awaiting
        asyncio.create_task(self._safe_background_send(payload))

    async def _safe_background_send(self, payload: Dict[str, Any]) -> None:
        """
        Ensures background errors don't crash the event loop.
        """

        print("[NOTIFICATION SERVICE] Background send started")

        try:
            await self._send(payload)
            print("[NOTIFICATION SERVICE] Background send completed")

        except Exception as e:
            print("[NOTIFICATION SERVICE] Background send failed")
            print(f"[NOTIFICATION SERVICE] Error: {str(e)}")
            pass

__all__ = ["NotificationService"]