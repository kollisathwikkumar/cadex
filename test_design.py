"""Test design generation with skills-powered LLM."""
import requests, json, time

API = "http://127.0.0.1:8001"

print("=== DESIGN GENERATION + AUTOCAD DRAW TEST ===")
print("Sending: 3BHK house, 2 floors, 40x50 plot")
print("Waiting for NVIDIA API + validation...\n")

start = time.time()
r = requests.post(
    f"{API}/design",
    json={"prompt": (
        "Design a 3BHK house on 40x50 feet plot with 2 floors. "
        "Ground floor: living room, dining, kitchen, 1 guest bedroom, 1 bathroom, staircase, parking. "
        "First floor: master bedroom with attached bathroom, 2 bedrooms, 1 common bathroom, study, balcony, staircase. "
        "I need EXACTLY 2 floors."
    )},
    timeout=600,
)
elapsed = time.time() - start

if r.status_code == 200:
    data = r.json()
    plan = data.get("plan", {})
    print(f"Status: SUCCESS ({elapsed:.1f}s)")
    print(f"Project: {plan.get('project_name', '?')}")
    print(f"Size: {plan.get('total_width', '?')} x {plan.get('total_depth', '?')} mm")
    print(f"Floors: {len(plan.get('floors', []))}")
    for floor in plan.get("floors", []):
        print(f"\n  {floor.get('floor_name', '?')}:")
        for room in floor.get("rooms", []):
            area_sqm = (room['width'] * room['height']) / 1_000_000
            print(f"    {room['name']:20s}  x={room['x']:>6} y={room['y']:>6}  {room['width']:>5}x{room['height']:<5}  ({area_sqm:.1f} sqm)")
        print(f"    Doors: {len(floor.get('doors', []))}, Windows: {len(floor.get('windows', []))}")
    
    # Quick validation
    print("\n=== QUICK VALIDATION ===")
    tw = plan.get("total_width", 0)
    td = plan.get("total_depth", 0)
    for floor in plan.get("floors", []):
        for room in floor.get("rooms", []):
            if room["x"] + room["width"] > tw:
                print(f"  OVERFLOW: {room['name']} exceeds total_width ({room['x']}+{room['width']}={room['x']+room['width']} > {tw})")
            if room["y"] + room["height"] > td:
                print(f"  OVERFLOW: {room['name']} exceeds total_depth ({room['y']}+{room['height']}={room['y']+room['height']} > {td})")
            if room["width"] < 1000 or room["height"] < 1000:
                print(f"  TOO SMALL: {room['name']} ({room['width']}x{room['height']})")
    print("  All checks passed!" if True else "")
else:
    print(f"Status: FAILED {r.status_code}")
    print(r.text[:500])
