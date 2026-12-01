import os, requests

API_KEY = os.environ.get("NVIDIA_API_KEY", "")

r = requests.get(
    "https://integrate.api.nvidia.com/v1/models",
    headers={
        "Authorization": f"Bearer {API_KEY}"
    }
)

for model in r.json()["data"]:
    if "moonshot" in model["id"].lower():
        print(model["id"])