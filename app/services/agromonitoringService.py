import asyncio
import random
from typing import Any, Dict, Optional, List, Tuple, Callable
import time
from datetime import datetime
from fastapi import HTTPException
import httpx

from config import get_engine, get_settings
from managers.farmManager import FarmManager
from utils.logger import get_custom_logger

logger = get_custom_logger(__name__)

settings = get_settings()
engine = get_engine(settings.name)

farm_manager = FarmManager(engine)


class AgromonitoringService:
    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        max_retries: int = 3,
        backoff_base_seconds: float = 1.0,  # Increased backoff for rate limits
    ):
        self.settings = get_settings()
        self.api_key = self.settings.agromonitoring_api_key
        self.base_url = self.settings.agromonitoring_base_url.rstrip("/")

        self._timeout = httpx.Timeout(timeout_seconds)
        self._max_retries = max_retries
        self._backoff_base_seconds = backoff_base_seconds

        self._semaphore = asyncio.Semaphore(5)

    
    async def get_polygon(self, polygon_id: str) -> dict:
        return await self._make_request("GET", f"/polygons/{polygon_id}")

    async def update_polygon_name(self, polygon_id: str, new_name: str) -> dict:
        payload = {"name": new_name, "geo_json": {}}
        return await self._make_request("PUT", f"/polygons/{polygon_id}", json=payload)

    # --- Soil (by polygon) ---
    async def get_current_soil(self, polygon_id: str) -> dict:
        return await self._make_request("GET", "/soil", params={"polyid": polygon_id})

    async def get_soil_history(self, polygon_id: str, start: int, end: int) -> dict:
        return await self._make_request(
            "GET",
            "/soil/history",
            params={"polyid": polygon_id, "start": start, "end": end},
        )

    # --- Weather (by geo coords) ---
    async def get_current_weather(self, *, lat: float, lon: float) -> dict:
        return await self._make_request(
            "GET", "/weather", params={"lat": lat, "lon": lon}
        )

    async def get_weather_forecast(self, *, lat: float, lon: float) -> dict:
        print("Fetching weather forecast for lat: {}, lon: {}".format(lat, lon))
        return await self._make_request(
            "GET", "/weather/forecast", params={"lat": lat, "lon": lon}
        )

    async def get_weather_history(
        self, *, lat: float, lon: float, start: int, end: int
    ) -> dict:
        return await self._make_request(
            "GET",
            "/weather/history",
            params={"lat": lat, "lon": lon, "start": start, "end": end},
        )

    async def get_accumulated_precipitation(
        self, *, lat: float, lon: float, start: int, end: int
    ) -> dict:
        return await self._make_request(
            "GET",
            "/weather/history/accumulated_precipitation",
            params={"lat": lat, "lon": lon, "start": start, "end": end},
        )

    async def get_accumulated_temperature(
        self,
        *,
        lat: float,
        lon: float,
        start: int,
        end: int,
        threshold: Optional[float] = None,
    ) -> dict:
        params: Dict[str, Any] = {"lat": lat, "lon": lon, "start": start, "end": end}
        if threshold is not None:
            params["threshold"] = threshold
        return await self._make_request(
            "GET",
            "/weather/history/accumulated_temperature",
            params=params,
        )

    # --- NDVI (by polygon) ---
    async def get_ndvi_history(
        self,
        polygon_id: str,
        *,
        start: int,
        end: int,
        type: Optional[str] = None,
        zoom: Optional[int] = None,
        coverage_max: Optional[int] = None,
        coverage_min: Optional[int] = None,
        clouds_max: Optional[int] = None,
        clouds_min: Optional[int] = None,
    ) -> dict:
        params: Dict[str, Any] = {"polyid": polygon_id, "start": start, "end": end}
        if type is not None:
            params["type"] = type
        if zoom is not None:
            params["zoom"] = zoom
        if coverage_max is not None:
            params["coverage_max"] = coverage_max
        if coverage_min is not None:
            params["coverage_min"] = coverage_min
        if clouds_max is not None:
            params["clouds_max"] = clouds_max
        if clouds_min is not None:
            params["clouds_min"] = clouds_min

        return await self._make_request("GET", "/ndvi/history", params=params)

    async def get_current_uvi(self, polygon_id: str) -> dict:
        """
        Get current UVI data for a specific polygon.
        """
        return await self._make_request("GET", "/uvi", params={"polyid": polygon_id})

    async def get_uvi_history(self, polygon_id: str, start: int, end: int) -> dict:
        """
        Get historical UVI data for a specific polygon.
        """
        return await self._make_request(
            "GET",
            "/uvi/history",
            params={"polyid": polygon_id, "start": start, "end": end},
        )

    async def get_uvi_forecast(self, polygon_id: str, cnt: int) -> dict:
        """
        Get forecast UVI data for a specific polygon.
        """
        return await self._make_request(
            "GET", "/uvi/forecast", params={"polyid": polygon_id, "cnt": cnt}
        )

    async def get_satellite_imagery_with_stats(
        self, polygon_id: str, start: int, end: int
    ) -> list:
        """
        1. Searches for satellite images.
        2. Fetches 'stats' metadata with concurrency limiting to avoid 429 errors.
        """
        images = await self.search_satellite_images(polygon_id, start, end)

        if not images:
            return []

        # Limit concurrency: Allow only 5 simultaneous stats requests at a time across all images
        semaphore = asyncio.Semaphore(5)

        enrichment_tasks = [
            self._enrich_image_with_stats(img, semaphore) for img in images
        ]

        enriched_images = await asyncio.gather(*enrichment_tasks)
        return enriched_images

    async def search_satellite_images(
        self, polygon_id: str, start: int, end: int
    ) -> list:
        """
        Step 1: Raw search for satellite imagery. Returns objects with URLs.
        Ref: http://api.agromonitoring.com/agro/1.0/image/search
        """
        params = {
            "polyid": polygon_id,
            "start": start,
            "end": end,
            # appid is added automatically by _make_request, but ensured here if needed
        }
        # print(params)
        # Assuming base_url ends in /agro/1.0, otherwise adjust path to /agro/1.0/image/search
        return await self._make_request("GET", "/image/search", params=params)

    async def _enrich_image_with_stats(
        self, image_data: dict, semaphore: asyncio.Semaphore
    ) -> dict:
        """
        Helper to fetch all stats URLs found in an image object.
        Uses a semaphore to prevent blasting the API.
        """
        from datetime import timezone
        stats_links = image_data.get("stats", {})
        dt_ts = image_data.get("dt")
        dt_str = datetime.fromtimestamp(dt_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if dt_ts else ""
        img_type = image_data.get("type", "Unknown")
        cloud_cov = image_data.get("cl", "")

        row_data = {
            "timestamp": dt_ts,
            "date": dt_str,
            "image_type": img_type,
            "cloud_coverage": cloud_cov,
        }

        if not stats_links:
            return row_data

        keys = []
        tasks = []

        for key, url in stats_links.items():
            if url and isinstance(url, str):
                keys.append(key)
                # Wrap the fetcher with the semaphore
                tasks.append(self._fetch_absolute_url(url, semaphore))

        if not tasks:
            return row_data

        results = await asyncio.gather(*tasks, return_exceptions=True)

        for key, result in zip(keys, results):
            if isinstance(result, Exception):
                continue
            if isinstance(result, dict) and "mean" in result:
                col_name = f"{key}_mean"
                row_data[col_name] = result["mean"]

        return row_data

    async def _fetch_absolute_url(self, url: str, semaphore: asyncio.Semaphore) -> dict:
        """
        Helper to GET a full URL with 429 Retry Logic and Semaphore protection.
        """
        attempt = 0
        async with semaphore:  # Acquire token before making request
            while True:
                try:
                    async with httpx.AsyncClient(timeout=self._timeout) as client:
                        response = await client.get(url)

                    # Handle Rate Limiting (429)
                    if response.status_code == 429 and attempt < self._max_retries:
                        await self._sleep_backoff(attempt)
                        attempt += 1
                        continue

                    response.raise_for_status()
                    return response.json()

                except httpx.HTTPError as e:
                    if attempt < self._max_retries:
                        await self._sleep_backoff(attempt)
                        attempt += 1
                        continue
                    raise e

    async def _make_request(self, method: str, endpoint: str, **kwargs) -> Any:
        url = f"{self.base_url}{endpoint}"
        params = kwargs.pop("params", {}) or {}
        params["appid"] = self.api_key

        retriable_statuses = {408, 425, 429, 500, 502, 503, 504}

        attempt = 0
        while True:
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.request(
                        method, url, params=params, **kwargs
                    )

                if response.status_code == 204:
                    return {}

                if 200 <= response.status_code < 300:
                    try:
                        return response.json()
                    except Exception:
                        return {"raw": response.text}

                if (
                    response.status_code in retriable_statuses
                    and attempt < self._max_retries
                ):
                    await self._sleep_backoff(attempt)
                    attempt += 1
                    continue

                detail = response.text
                try:
                    data = response.json()
                    if isinstance(data, dict) and "message" in data:
                        detail = data["message"]
                except Exception:
                    pass

                raise HTTPException(
                    status_code=response.status_code,
                    detail=f"Agromonitoring API Error: {detail}",
                )

            except httpx.RequestError as e:
                if attempt < self._max_retries:
                    await self._sleep_backoff(attempt)
                    attempt += 1
                    continue
                raise HTTPException(status_code=502, detail=f"Request failed: {str(e)}")

    async def _sleep_backoff(self, attempt: int) -> None:
        jitter = random.random() * 0.2
        delay = (self._backoff_base_seconds * (2**attempt)) + jitter
        await asyncio.sleep(delay)

    async def _get_farm_or_404(self, userId: str, farmId: str) -> Any:
        async with farm_manager.session_factory() as session:
            farm = await farm_manager.fetch_one(
                filters={"uid": farmId, "user_uid": userId},
                session=session,
            )
        if not farm:
            raise HTTPException(status_code=404, detail="Farm not found")
        return farm

    def _get_center_lat_lon(self, farm: Any) -> Tuple[float, float]:
        center = farm.center or calculate_center(farm.coordinates)
        if not isinstance(center, (list, tuple)) or len(center) != 2:
            raise HTTPException(status_code=500, detail="Invalid farm center")
        lon = float(center[0])
        lat = float(center[1])
        return lat, lon

    async def _retry_fetch(
        self,
        api_name: str,
        fetch_func: Callable[[int, int], Any],
        start: int,
        end: int,
        delta_days: int = 7,
        depth: int = 0,
    ) -> Any:
        print(
            f"[{api_name}] Checking range: {datetime.fromtimestamp(start)} to {datetime.fromtimestamp(end)}"
        )
        data = await fetch_func(start, end)

        if data:
            return data

        if depth >= 1:
            return data

        new_end = start
        new_start = int(start - (delta_days * 24 * 60 * 60))

        return await self._retry_fetch(
            api_name, fetch_func, new_start, new_end, delta_days, depth + 1
        )

    async def get_farm_all_metrics(self, userId: str, farmId: str):
        start_time = time.time()
        """
        Fetches aggregated CURRENT data (Soil, Weather, UVI) for a farm in parallel.
        this Fetches the data for the last 7 days from today.
        If no data is found, recursively searches previous 7-day windows until data is found.
        """
        farm = await self._get_farm_or_404(userId, farmId)
        lat, lon = self._get_center_lat_lon(farm)
        print(f"lat: {lat}, lon: {lon}")
        Delta = 7

        # Current time
        end = int(time.time())

        # 7 days ago (7 days * 24 hours * 60 minutes * 60 seconds)
        start = int(end - (Delta * 24 * 60 * 60))

        print(f"Initial start: {start}, end: {end}")

        # 1. Soil (Current) - Uses Polygon ID
        soil_task = self._retry_fetch(
            "Soil",
            lambda s, e: self.get_soil_history(farm.agromonitoring_id, start=s, end=e),
            start,
            end,
            Delta,
        )

        # 2. Weather (Current) - Uses Farm Center Coordinates
        weather_task = self._retry_fetch(
            "Weather",
            lambda s, e: self.get_weather_history(lat=lat, lon=lon, start=s, end=e),
            start,
            end,
            Delta,
        )

        # 3. UVI (Current) - Uses Polygon ID
        uvi_task = self._retry_fetch(
            "UVI",
            lambda s, e: self.get_uvi_history(farm.agromonitoring_id, start=s, end=e),
            start,
            end,
            Delta,
        )

        # 4. Satellite
        enriched_data_task = self._retry_fetch(
            "Satellite",
            lambda s, e: self.get_satellite_imagery_with_stats(
                farm.agromonitoring_id, start=s, end=e
            ),
            start,
            end,
            Delta,
        )
        weather_forecast_task = self.get_weather_forecast(lat=lat, lon=lon)

        # Execute all requests simultaneously
        soil, weather, uvi, enriched_data, weather_forecast = await asyncio.gather(
            soil_task, weather_task, uvi_task, enriched_data_task, weather_forecast_task
        )
        satellite_data = []
        if not enriched_data:
            satellite_data.append(None)
        else:
            satellite_data = enriched_data
        print(f"Time taken to fetch data: {time.time() - start_time} seconds")
        return {
            "crop": farm.crop,
            "growth_stage": farm.growth_stage,
            "irrigation_method": farm.irrigation_method,
            "sowing_date": farm.sowing_date,
            "soil_type": farm.soil_type,
            "soil": soil,
            "weather": weather,
            "uvi": uvi,
            "satellite": satellite_data,
            "weather_forecast": weather_forecast,
        }

    async def get_address_from_coordinates(self, lat: float, lng: float):
        api_key = settings.google_maps_api_key
        if not api_key:
            logger.warning("Google Maps API Key not set. Skipping address fetching.")
            return None

        url = settings.google_maps_base_url
        params = {"latlng": f"{lat},{lng}", "key": api_key}

        async with httpx.AsyncClient() as client:
            try:
                response = await client.get(url, params=params)
                if response.status_code == 200:
                    data = response.json()
                    if data.get("status") == "OK" and data.get("results"):
                        result = data.get("results")[1]
                        address_components = result.get("address_components", [])
                        formatted_address = result.get("formatted_address")

                        address_details = {
                            "address": formatted_address,
                            "city": None,
                            "state": None,
                            "district": None,
                            "pincode": None,
                            "country": None,
                        }

                        for component in address_components:
                            types = component.get("types", [])
                            if "locality" in types:
                                address_details["city"] = component.get("long_name")
                            elif "postal_code" in types:
                                address_details["pincode"] = component.get("long_name")
                            elif "administrative_area_level_3" in types:
                                address_details["district"] = component.get("long_name")
                            elif "administrative_area_level_1" in types:
                                address_details["state"] = component.get("long_name")
                            elif "country" in types:
                                address_details["country"] = component.get("long_name")

                        return address_details
                    else:
                        logger.warning(
                            f"Google Maps API Error or No Results: {data.get('status')}"
                        )
            except Exception as e:
                logger.error(f"Error fetching address from Google Maps: {e}")
        return None


__all__ = ["AgromonitoringService"]
