"""Test design generation with validation + self-correction."""
import json, time, sys
sys.path.insert(0, ".")
from core.llm_agent import LLMAgent
from core.design_generator import DesignGenerator

class FakeBridge:
    """Mock bridge for testing without AutoCAD."""
    def connect(self): return True
    def ensure_layer(self, *a): pass
    def draw_rectangle(self, *a, **kw): pass
    def draw_line(self, *a, **kw): pass
    def draw_arc(self, *a, **kw): pass
    def add_text(self, *a, **kw): pass
    def zoom_extents(self): pass
    def regen(self): pass

llm = LLMAgent()
gen = DesignGenerator(FakeBridge(), llm)

prompt = (
    "Design a 4BHK luxury villa on a 50x60 feet plot, 3 floors. "
    "Ground floor: entrance foyer, large living room, dining hall, modular kitchen, utility room, servant room with toilet, staircase, 2-car parking. "
    "First floor: master suite with walk-in closet and attached bathroom, 2 large bedrooms each with attached bathroom, family lounge, balcony, staircase. "
    "Second floor: 1 bedroom with bathroom, home theater room, terrace garden, utility room, staircase. "
    "I need EXACTLY 3 floors."
)

print("=== DESIGN TEST WITH VALIDATION ===")
print(f"Prompt: {prompt[:80]}...")
print()

start = time.time()
plan = gen._generate_with_validation(prompt)
elapsed = time.time() - start

print(f"\nTime: {elapsed:.1f}s")
print(f"Project: {plan.get('project_name', '?')}")
print(f"Size: {plan.get('total_width', '?')} x {plan.get('total_depth', '?')} mm")
print(f"Floors: {len(plan.get('floors', []))}")

for f in plan.get("floors", []):
    fn = f.get("floor_name", "?")
    print(f"\n  {fn}: {len(f.get('rooms',[]))} rooms, {len(f.get('doors',[]))} doors, {len(f.get('windows',[]))} windows")
    for r in f.get("rooms", []):
        area = r["width"] * r["height"] / 1_000_000
        x2 = r["x"] + r["width"]
        y2 = r["y"] + r["height"]
        print(f"    {r['name']:25s}  ({r['x']:>5},{r['y']:>5}) → ({x2:>5},{y2:>5})  {r['width']:>5}x{r['height']:<5}  {area:.1f}sqm")

# Final validation
print("\n=== FINAL VALIDATION ===")
errors = DesignGenerator.validate_plan(plan)
if errors:
    print(f"ERRORS ({len(errors)}):")
    for e in errors:
        print(f"  {e}")
else:
    print("ALL CHECKS PASSED — No overlaps, no boundary violations!")
