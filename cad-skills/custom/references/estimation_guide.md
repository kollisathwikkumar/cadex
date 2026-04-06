# Estimation Guide for Unknown Building Types

When the user requests a layout for a building type not covered by existing domain
skills (e.g., fire station, data center, airport terminal, museum, library, spa,
animal shelter), use this structured estimation approach.

---

## Step 1 — Functional Analogy

Map the unknown building type to the closest known domain:

| Unknown Type       | Closest Analogy    | Reasoning                                    |
|--------------------|--------------------|----------------------------------------------|
| Fire Station       | Warehouse          | Large vehicle bays, equipment storage         |
| Data Center        | Warehouse          | Large open halls, controlled access           |
| Museum             | Retail             | Exhibition flow, visitor circulation          |
| Library            | School             | Reading rooms, study areas, stack zones       |
| Spa                | Gym                | Treatment rooms, wet areas, locker rooms      |
| Airport Terminal   | Hospital           | Large corridors, zoned areas, security gates  |
| Animal Shelter     | Hospital           | Treatment rooms, holding areas, isolation     |
| Community Center   | School             | Multi-purpose halls, offices, event spaces    |
| Religious Building | Custom             | Large assembly hall + support rooms           |
| Laboratory         | Hospital           | Controlled rooms, corridors, equipment zones  |

Use the analogy domain's clearance, wall thickness, and room proportions as defaults.

---

## Step 2 — Size Estimation by Use Type

When no room standard exists, estimate room size by its function:

| Function Category  | Typical Width (mm) | Typical Depth (mm) | Min Area (sqm) |
|--------------------|--------------------|---------------------|-----------------|
| Large assembly     | 10000–20000        | 8000–15000          | 80–300          |
| Vehicle bay        | 4000–6000          | 8000–12000          | 32–72           |
| Office/admin       | 3000–4500          | 3000–4000           | 9–18            |
| Storage/utility    | 2500–4000          | 2500–3500           | 6–14            |
| Bathroom/WC        | 1500–2500          | 2000–3000           | 3–7.5           |
| Corridor           | 1800–3000          | (full length)       | —               |
| Reception/lobby    | 4000–6000          | 3000–5000           | 12–30           |
| Equipment room     | 3000–5000          | 3000–5000           | 9–25            |
| Kitchenette/pantry | 2000–3500          | 2000–3000           | 4–10.5          |

---

## Step 3 — Flagging Protocol

For ANY room where size is estimated (not from a domain standard):

1. Set `estimated: true` in the room object
2. Add room name to `flagged_estimated_rooms` array at root level
3. Add a note explaining the estimation basis:
   `"note": "Estimated from warehouse/vehicle bay analogy"`

This tells downstream validators and the user that these dimensions are approximate.

---

## Step 4 — Layout Principles for Unknown Types

When no domain-specific zoning rules exist, apply these universal principles:

1. **Public-first placement:** Entry, reception, and visitor areas go at the front
   (lowest y values, near the south/entrance side).
2. **Service at the back:** Storage, utility, and staff-only areas go at the rear
   (highest y values).
3. **Wet area clustering:** Bathrooms, kitchens, and wet utility rooms should be
   adjacent to minimize plumbing runs.
4. **Accessibility:** Main corridors minimum 1800mm wide. At least one accessible
   bathroom per floor.
5. **Emergency egress:** At least 2 exits per floor for areas > 500 sqm.
   Maximum travel distance to exit: 30m (30000mm).

---

## Step 5 — Validation Safety Net

All estimated rooms go through the same 13-check validator as standard rooms.
The validator catches geometric errors regardless of building type. If unsure
about room proportions, make rooms slightly LARGER than estimated — it's easier
to shrink a room than to discover it's too small after placement.
