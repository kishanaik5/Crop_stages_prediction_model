import requests
import json
import time

BASE_URL = "http://localhost:8000/api/v1/prediction"

user_id = "users_9ae40314-a1f4-4e88-8ea5-69eb7c8e1217"
farm1_id = "farms_5c4780a2-738f-4fa8-a9b3-cd434cc88c2e"
farm2_id = "farms_05141c6f-1b19-4246-89c9-86f2857dbd32"

def main():
    print("--- 1. Set Farm 1 to Rice ---")
    resp = requests.post(f"{BASE_URL}/preference/crop", json={
        "user_id": user_id,
        "farm_id": farm1_id,
        "crop_name": "Rice"
    })
    print(resp.status_code, resp.text)

    print("\n--- 2. Set Farm 2 to Jute ---")
    resp = requests.post(f"{BASE_URL}/preference/crop", json={
        "user_id": user_id,
        "farm_id": farm2_id,
        "crop_name": "Jute"
    })
    print(resp.status_code, resp.text)

    print("\n--- 3. Fetch Farm 1 Pest in Kannada (kn) ---")
    start = time.time()
    resp = requests.get(f"{BASE_URL}/{farm1_id}/pest?lang=kn")
    end = time.time()
    print(f"Time taken: {end - start:.2f} seconds")
    print(resp.status_code)
    try:
        print(json.dumps(resp.json(), indent=2, ensure_ascii=False))
    except:
        print(resp.text)

    print("\n--- 4. Fetch Farm 2 Pest in English (en) ---")
    start = time.time()
    resp = requests.get(f"{BASE_URL}/{farm2_id}/pest?lang=en")
    end = time.time()
    print(f"Time taken: {end - start:.2f} seconds")
    print(resp.status_code)
    try:
        print(json.dumps(resp.json(), indent=2, ensure_ascii=False))
    except:
        print(resp.text)

if __name__ == "__main__":
    main()
