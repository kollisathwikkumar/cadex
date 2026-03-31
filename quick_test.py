"""Quick test: validate live drawing + show issues."""
import requests, json

API = "http://127.0.0.1:8001"

print("=== LIVE VALIDATION ===")
r = requests.post(f"{API}/validate", json={})
data = r.json()
print(json.dumps(data, indent=2, default=str)[:2000])
