import httpx
from config import get_settings

async def get_pincode_from_lat_long(lat: float, long: float) -> tuple[str, str]:
    """
    Reverse geocodes lat, long to find the postal code and location name.
    Returns: (postal_code, location_name)
    """
    settings = get_settings()
    url = settings.google_maps_base_url
    params = {
        "latlng": f"{lat},{long}",
        "key": settings.google_maps_api_key
    }
    
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
            
            if not data.get("results"):
                return None, None
                
            postal_code = None
            locality = None
            administrative_area_level_1 = None
            
            for component in data["results"][0]["address_components"]:
                if "postal_code" in component["types"]:
                    postal_code = component["long_name"]
                if "locality" in component["types"]:
                    locality = component["long_name"]
                if "administrative_area_level_1" in component["types"]:
                    administrative_area_level_1 = component["short_name"]
                    
            location_parts = []
            if locality:
                location_parts.append(locality)
            if administrative_area_level_1:
                location_parts.append(administrative_area_level_1)
                
            location_name = ", ".join(location_parts) if location_parts else "Unknown Location"
            
            return postal_code, location_name
            
        except httpx.HTTPError as e:
            print(f"HTTP error occurred during geocoding: {e}")
            return None, None
        except Exception as e:
            print(f"An error occurred during geocoding: {e}")
            return None, None
