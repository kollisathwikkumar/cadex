"""Quick test: restaurant + hospital layout generation."""
import sys, time
sys.path.insert(0, ".")

from core.design_generator import DesignGenerator

class FakeBridge:
    def __getattr__(self, name):
        return lambda *a, **kw: None

from core.llm_agent import LLMAgent
gen = DesignGenerator(FakeBridge(), LLMAgent())

# ---------------------------------------------------------------
# Test 1: Restaurant
# ---------------------------------------------------------------
print("=" * 60)
print("TEST 1: Restaurant Layout")
print("=" * 60)
prompt = (
    "Design a restaurant on 50x40 feet plot with dining area for 40 people, "
    "kitchen, bar counter, private dining room, 2 restrooms, storage, and reception area"
)
print(f"Prompt: {prompt[:80]}...")

start = time.time()
plan = gen._generate_with_validation(prompt, design_type="restaurant")
elapsed = time.time() - start

dt = plan.get("design_type", "?")
tw = plan.get("total_width", "?")
td = plan.get("total_depth", "?")
print(f"Time: {elapsed:.1f}s | Type: {dt} | Canvas: {tw}x{td}")

for f in plan.get("floors", []):
    print(f"\n  {f.get('floor_name', '?')}:")
    for r in f.get("rooms", []):
        area = (r["width"] * r["height"]) / 1_000_000
        print(f"    {r['name']:25s} x={r['x']:>6} y={r['y']:>6}  {r['width']:>5}x{r['height']:<5}  ({area:.1f} sqm)")
    print(f"    Doors: {len(f.get('doors', []))}")

errors = DesignGenerator.validate_plan(plan)
print(f"\nValidation errors: {len(errors)}")
for e in errors:
    print(f"  - {e}")
r1 = "PASS" if not errors else "FAIL"
print(f"\nRESTAURANT: {r1}")

# ---------------------------------------------------------------
# Test 2: Hospital
# ---------------------------------------------------------------
print("\n" + "=" * 60)
print("TEST 2: Hospital Layout")
print("=" * 60)
prompt2 = (
    "Design a small hospital on 80x60 feet plot with OPD area, 2 consultation rooms, "
    "emergency room, ICU with 4 beds, pharmacy, diagnostic lab, X-ray room, "
    "waiting area, reception, admin office, restrooms, and storage"
)
print(f"Prompt: {prompt2[:80]}...")

start2 = time.time()
plan2 = gen._generate_with_validation(prompt2, design_type="hospital")
elapsed2 = time.time() - start2

dt2 = plan2.get("design_type", "?")
tw2 = plan2.get("total_width", "?")
td2 = plan2.get("total_depth", "?")
print(f"Time: {elapsed2:.1f}s | Type: {dt2} | Canvas: {tw2}x{td2}")

for f in plan2.get("floors", []):
    print(f"\n  {f.get('floor_name', '?')}:")
    for r in f.get("rooms", []):
        area = (r["width"] * r["height"]) / 1_000_000
        print(f"    {r['name']:25s} x={r['x']:>6} y={r['y']:>6}  {r['width']:>5}x{r['height']:<5}  ({area:.1f} sqm)")
    print(f"    Doors: {len(f.get('doors', []))}")

errors2 = DesignGenerator.validate_plan(plan2)
print(f"\nValidation errors: {len(errors2)}")
for e in errors2:
    print(f"  - {e}")
r2 = "PASS" if not errors2 else "FAIL"
print(f"\nHOSPITAL: {r2}")

# ---------------------------------------------------------------
print("\n" + "=" * 60)
print("SUMMARY")
print("=" * 60)
print(f"Restaurant: {r1} ({elapsed:.1f}s)")
print(f"Hospital:   {r2} ({elapsed2:.1f}s)")
