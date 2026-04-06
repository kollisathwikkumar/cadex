# Hospital Special Requirements

## Operating Theatre (OT) — Sterile Zone

### Sterile Corridor
- MUST be a separate room connecting OT rooms and scrub stations
- Width: minimum 2000mm
- Doors: `[]` (empty array — open passage, no physical doors)
- Only sterile-gowned personnel enter this corridor
- Laminar airflow: positive pressure relative to surrounding areas

### Scrub Station
- Adjacent to the sterile corridor
- Doors: `[]` (empty array — open wet zone, no physical door)
- Minimum size: 2000 × 1500mm
- Contains surgical scrub sinks
- Add note: `"open wet zone, no physical door"`

### OT Room Requirements
- Minimum 6000 × 6000mm per theatre
- Minimum 2000mm clearance between adjacent OT rooms
- Laminar airflow with HEPA filtration
- Positive pressure to prevent outside air ingress
- No windows (controlled environment)

---

## CSSD (Central Sterile Supply Department)

### Unidirectional Flow
CSSD MUST have TWO separate corridor rooms to enforce one-way instrument flow:

1. **CSSD Dirty Corridor** — receives contaminated instruments from OT/wards
2. **CSSD Clean Corridor** — dispatches sterilized instruments

### Layout Rules
- Dirty and clean corridors MUST NOT be adjacent
- Processing rooms (washing, autoclaving, packaging) sit between them
- Flow direction: Dirty → Wash → Autoclave → Package → Clean
- Staff must change gowns between dirty and clean zones

```
[Dirty Corridor] → [Wash Room] → [Autoclave Room] → [Packaging] → [Clean Corridor]
     ↑                                                                    ↓
   FROM OT/WARDS                                              TO OT/WARDS (sterile)
```

---

## MRI Suite

### RF Shielding
- MRI room requires a copper Faraday cage (RF shielded enclosure)
- All penetrations (doors, windows, HVAC, plumbing) must maintain RF integrity
- Door: RF-shielded door with pneumatic seal

### Quench Pipe
- Diameter: 250mm
- Material: non-ferromagnetic stainless steel
- Route: from MRI magnet → through ceiling → above roof level
- MUST vent to exterior atmosphere, not into building HVAC
- Add annotation: `"quench_pipe": {"diameter_mm": 250, "route": "roof_exterior"}`

### 5-Gauss Line
- Extends approximately 3000mm from magnet center in all directions
- No ferromagnetic objects within this zone
- Control room must be outside 5-gauss line
- Annotate the zone boundary in the layout

---

## ICU Requirements

### Bed Bay Calculation
```
bed_bay_width = 2400mm (min per bed)
bed_bay_depth = 3000mm (min per bed)
total_icu_width = num_beds × bed_bay_width + (num_beds - 1) × partition_width
```

For 8-bed ICU:
- Width = 8 × 2400 + 7 × 200 = 20,600mm (or arrange in 2 rows)
- Depth = 3000mm per row + 2400mm central nurse station corridor

### Access Control
- Single controlled entry point with security door
- Double-leaf doors (1500mm+) for gurney access
- Nursing station MUST have direct visual line to all beds
- Clean utility and dirty utility on OPPOSITE sides of nursing station

---

## Clean/Dirty Utility Separation

### Pressure Zones
- Clean utility: slight positive pressure (clean air flows OUT)
- Dirty utility: slight negative pressure (contaminated air stays IN)
- Nursing station: neutral pressure

### Placement Rule
```
[Clean Utility] ← NURSING STATION → [Dirty Utility]
(left side)                           (right side)
     ↑                                      ↑
  Positive pressure                  Negative pressure
```

NEVER place clean utility adjacent to dirty utility. The nursing station
MUST be between them.

---

## NBC and NABH Compliance Notes

- **Corridor width:** minimum 2400mm for stretcher movement (NBC)
- **Ramp gradient:** maximum 1:12 for wheelchair access (NBC)
- **Fire escape:** every 30m travel distance (NBC fire safety)
- **Ceiling height:** minimum 3600mm in patient areas (NABH)
- **Ventilation:** 6–12 air changes per hour in clinical areas (NABH)
- **OT air changes:** minimum 20 per hour with HEPA (NABH)
- **Infection zones:** Red (high risk), Yellow (moderate), Green (low)
