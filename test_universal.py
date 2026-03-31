"""Test: universal design generation — office, warehouse, site plan."""
import json, sys, time
sys.path.insert(0, ".")

from core.design_generator import DesignGenerator, DESIGN_TYPES

# Fake bridge for testing (no AutoCAD needed)
class FakeBridge:
    def __getattr__(self, name):
        return lambda *a, **kw: None

from core.llm_agent import LLMAgent

bridge = FakeBridge()
llm = LLMAgent()
gen = DesignGenerator(bridge, llm)

# ---------------------------------------------------------------
# Test 1: Design type detection
# ---------------------------------------------------------------
print("=" * 60)
print("TEST 1: Design type detection")
print("=" * 60)
tests = [
    ("Design a 3BHK house on 40x50 plot", "building"),
    ("Create an office layout with 20 workstations, 2 conference rooms", "office"),
    ("Design a warehouse with loading docks and storage racks", "warehouse"),
    ("Create a site plan for a residential township", "site_plan"),
    ("Design a coworking space with open plan and meeting rooms", "office"),
    ("Plan a logistics distribution center with packing zone", "warehouse"),
    ("Design a campus master plan with 3 buildings and parking", "site_plan"),
]
all_pass = True
for prompt, expected in tests:
    detected = gen.detect_design_type(prompt)
    status = "PASS" if detected == expected else "FAIL"
    if status == "FAIL":
        all_pass = False
    print(f"  [{status}] '{prompt[:50]}...' -> {detected} (expected {expected})")

print(f"\nDetection: {'ALL PASSED' if all_pass else 'SOME FAILED'}\n")

# ---------------------------------------------------------------
# Test 2: Office layout generation (LLM + validation)
# ---------------------------------------------------------------
print("=" * 60)
print("TEST 2: Office layout (LLM + validation)")
print("=" * 60)
prompt = (
    "Design an IT office on a 60x40 feet plot. Include: reception area, "
    "open workspace for 30 people, 2 manager cabins, 1 conference room, "
    "1 meeting room, pantry, server room, 2 restrooms, and a break area."
)
print(f"Prompt: {prompt[:80]}...")
print("Waiting for NVIDIA API...\n")

start = time.time()
plan = gen._generate_with_validation(prompt, design_type="office")
elapsed = time.time() - start

print(f"Time: {elapsed:.1f}s")
print(f"Design type: {plan.get('design_type', '?')}")
print(f"Clearance: {plan.get('clearance', '?')}mm")
print(f"Canvas: {plan.get('total_width', '?')} x {plan.get('total_depth', '?')}mm")

for floor in plan.get("floors", []):
    print(f"\n  {floor.get('floor_name', '?')}:")
    for room in floor.get("rooms", []):
        area = (room["width"] * room["height"]) / 1_000_000
        print(f"    {room['name']:25s}  x={room['x']:>6} y={room['y']:>6}  {room['width']:>5}x{room['height']:<5}  ({area:.1f} sqm)")
    print(f"    Doors: {len(floor.get('doors', []))}, Windows: {len(floor.get('windows', []))}")

# Validate
errors = DesignGenerator.validate_plan(plan)
print(f"\nValidation errors: {len(errors)}")
for e in errors:
    print(f"  - {e}")

print(f"\n{'ALL CHECKS PASSED' if not errors else 'HAS ERRORS'} for office layout\n")

# ---------------------------------------------------------------
# Test 3: Warehouse layout generation (LLM + validation)
# ---------------------------------------------------------------
print("=" * 60)
print("TEST 3: Warehouse layout (LLM + validation)")
print("=" * 60)
prompt2 = (
    "Design a logistics warehouse on 200x100 feet plot. Include: "
    "2 loading docks, main storage zone with racks, staging area, "
    "packing zone, dispatch area, quality check area, office, "
    "break room, and restroom."
)
print(f"Prompt: {prompt2[:80]}...")
print("Waiting for NVIDIA API...\n")

start2 = time.time()
plan2 = gen._generate_with_validation(prompt2, design_type="warehouse")
elapsed2 = time.time() - start2

print(f"Time: {elapsed2:.1f}s")
print(f"Design type: {plan2.get('design_type', '?')}")
print(f"Clearance: {plan2.get('clearance', '?')}mm")
print(f"Canvas: {plan2.get('total_width', '?')} x {plan2.get('total_depth', '?')}mm")

for floor in plan2.get("floors", []):
    print(f"\n  {floor.get('floor_name', '?')}:")
    for room in floor.get("rooms", []):
        area = (room["width"] * room["height"]) / 1_000_000
        print(f"    {room['name']:25s}  x={room['x']:>6} y={room['y']:>6}  {room['width']:>5}x{room['height']:<5}  ({area:.1f} sqm)")
    print(f"    Doors: {len(floor.get('doors', []))}, Windows: {len(floor.get('windows', []))}")

errors2 = DesignGenerator.validate_plan(plan2)
print(f"\nValidation errors: {len(errors2)}")
for e in errors2:
    print(f"  - {e}")

print(f"\n{'ALL CHECKS PASSED' if not errors2 else 'HAS ERRORS'} for warehouse layout\n")

# ---------------------------------------------------------------
# Summary
# ---------------------------------------------------------------
print("=" * 60)
print("SUMMARY")
print("=" * 60)
print(f"Detection tests: {'PASS' if all_pass else 'FAIL'}")
print(f"Office layout:   {'PASS' if not errors else 'FAIL'} ({elapsed:.1f}s, {len(errors)} errors)")
print(f"Warehouse layout: {'PASS' if not errors2 else 'FAIL'} ({elapsed2:.1f}s, {len(errors2)} errors)")
