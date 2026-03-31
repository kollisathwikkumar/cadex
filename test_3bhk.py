"""Test 3BHK 2-floor design generation directly."""
from core.llm_agent import LLMAgent
import json, time

agent = LLMAgent()
start = time.time()
result = agent.generate_design(
    "Design a modern 3BHK apartment on a 40x50 feet plot, 2 floors. "
    "Ground floor: large open living+dining, modular kitchen, guest bedroom "
    "with attached bath, parking for 2 cars. First floor: master bedroom with "
    "walk-in closet and attached bath, 2 kids bedrooms sharing a common bath, "
    "study room, balcony."
)
elapsed = time.time() - start

print(f"Time: {elapsed:.1f}s")
if "error" in result:
    print("ERROR:", str(result.get("error", ""))[:2000])
else:
    print(f"Project: {result.get('project_name', '?')}")
    print(f"Size: {result.get('total_width', '?')} x {result.get('total_depth', '?')}")
    print(f"Floors: {len(result.get('floors', []))}")
    for f in result.get("floors", []):
        print(f"\n  {f.get('floor_name', '?')}: {len(f.get('rooms', []))} rooms, {len(f.get('doors', []))} doors, {len(f.get('windows', []))} windows")
        for r in f.get("rooms", []):
            area = r["width"] * r["height"] / 1_000_000
            print(f"    {r['name']:25s}  x={r['x']:>6} y={r['y']:>6}  {r['width']:>5}x{r['height']:<5}  ({area:.1f} sqm)")
