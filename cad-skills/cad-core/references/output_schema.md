# Output Schema Reference

## Required JSON Structure

Every layout MUST produce this exact JSON structure. No extra keys. No missing keys.

```json
{
  "project_name": "string — descriptive name for the project",
  "wall_thickness": 150,
  "total_width": 9000,
  "total_depth": 12000,
  "floors": [
    {
      "floor_number": 0,
      "floor_name": "Ground Floor",
      "height_mm": 3200,
      "offset_y": 0,
      "rooms": [
        {
          "name": "Room Name",
          "x": 0,
          "y": 0,
          "width": 4500,
          "height": 4500
        }
      ],
      "doors": [
        {
          "room": "Room Name",
          "wall": "south",
          "offset": 1500,
          "width": 1200
        }
      ],
      "windows": [
        {
          "room": "Room Name",
          "wall": "west",
          "offset": 1500,
          "width": 1500
        }
      ]
    }
  ]
}
```

---

## Field-by-Field Annotations

### Top Level

| Field            | Type    | Description                                              |
|------------------|---------|----------------------------------------------------------|
| `project_name`   | string  | Human-readable project title                             |
| `wall_thickness` | integer | Wall thickness in mm (default 150, warehouse may use 200)|
| `total_width`    | integer | Building footprint width (X direction) in mm             |
| `total_depth`    | integer | Building footprint depth (Y direction) in mm             |
| `floors`         | array   | Array of floor objects, one per floor                    |

### Floor Object

| Field          | Type    | Description                                               |
|----------------|---------|-----------------------------------------------------------|
| `floor_number` | integer | 0 = ground, 1 = first, 2 = second, etc.                 |
| `floor_name`   | string  | "Ground Floor", "First Floor", "Terrace", etc.           |
| `height_mm`    | integer | Floor-to-floor height, typically 3000–3600               |
| `offset_y`     | integer | Y offset = floor_number × (total_depth + 2000). 0 for GF |
| `rooms`        | array   | All rooms on this floor                                  |
| `doors`        | array   | All doors on this floor                                  |
| `windows`      | array   | All windows on this floor                                |

### Room Object

| Field       | Type    | Description                                                    |
|-------------|---------|----------------------------------------------------------------|
| `name`      | string  | Unique human-readable name (e.g., "Bedroom 1")                |
| `x`         | integer | Interior left edge X coordinate in mm                          |
| `y`         | integer | Interior bottom edge Y coordinate in mm                        |
| `width`     | integer | Interior width (X direction) in mm                             |
| `height`    | integer | Interior depth (Y direction) in mm                             |
| `type`      | string  | **Optional.** `"parent"` (default), `"child"`, or `"connector"` |
| `parent_id` | string  | **Optional.** Name of parent room. null/omitted for parents    |
| `placement` | object  | **Optional.** Child placement: `{"anchor_wall":"south","position":"rear_left"}` |

#### Room Type Classification

- **parent** — Atomic units that touch building corridors. These get packed by the
  row-packing algorithm. Examples: Bedroom, Patient Room, Office Suite, Classroom.
- **child** — Nested spaces that exist INSIDE a parent. Never touch building corridors.
  They inherit egress through their parent. Examples: Bathroom (inside bedroom),
  Closet, Prep Room, Storage Nook.
- **connector** — Links two parent rooms. Examples: Jack-and-Jill bathroom (between
  two bedrooms), Airlock (between clean and dirty zones).

If `type` is omitted, the room is treated as `"parent"`.

#### Child Placement

Children reference their parent by `parent_id` (must match a parent `name` on the
same floor). The packing algorithm places ONLY parents; children are positioned
inside their parent after parent placement using `placement.anchor_wall`:

| anchor_wall | position     | Result                                    |
|-------------|-------------|-------------------------------------------|
| south       | rear_left   | Bottom-left corner of parent              |
| south       | rear_right  | Bottom-right corner of parent             |
| north       | front_left  | Top-left corner of parent                 |
| east        | entry_wall  | Right wall, vertically centered           |
| west        | window_wall | Left wall, vertically centered            |

#### Connector Placement

Connectors list TWO parent names. They are placed in the shared wall between the
parents. Example: `"parent_id": "Bedroom 1"`, `"shared_with": "Bedroom 2"`.

### Door Object

| Field    | Type    | Description                                                |
|----------|---------|------------------------------------------------------------|
| `room`   | string  | Must EXACTLY match a room name on this floor               |
| `wall`   | string  | One of: `north`, `south`, `east`, `west`                   |
| `offset` | integer | Distance from wall start to door start (mm)                |
| `width`  | integer | Door opening width in mm                                   |

### Window Object

| Field    | Type    | Description                                                |
|----------|---------|------------------------------------------------------------|
| `room`   | string  | Must EXACTLY match a room name on this floor               |
| `wall`   | string  | One of: `north`, `south`, `east`, `west`                   |
| `offset` | integer | Distance from wall start to window start (mm)              |
| `width`  | integer | Window width in mm                                         |

---

## Complete Worked Example (With Parent/Child Hierarchy)

A valid layout demonstrating parent rooms with nested children:

```json
{
  "project_name": "2-Bedroom House - 9x10m Plot",
  "wall_thickness": 150,
  "total_width": 9000,
  "total_depth": 10000,
  "floors": [
    {
      "floor_number": 0,
      "floor_name": "Ground Floor",
      "height_mm": 3200,
      "offset_y": 0,
      "rooms": [
        {
          "name": "Living Room",
          "x": 0,
          "y": 0,
          "width": 5000,
          "height": 4500,
          "type": "parent"
        },
        {
          "name": "Kitchen",
          "x": 5150,
          "y": 0,
          "width": 3850,
          "height": 4500,
          "type": "parent"
        },
        {
          "name": "Bedroom 1",
          "x": 0,
          "y": 4650,
          "width": 4500,
          "height": 5200,
          "type": "parent"
        },
        {
          "name": "Bathroom 1",
          "x": 0,
          "y": 4650,
          "width": 1800,
          "height": 2400,
          "type": "child",
          "parent_id": "Bedroom 1",
          "placement": {"anchor_wall": "south", "position": "rear_left"}
        },
        {
          "name": "Closet 1",
          "x": 2000,
          "y": 4650,
          "width": 1200,
          "height": 1500,
          "type": "child",
          "parent_id": "Bedroom 1",
          "placement": {"anchor_wall": "south", "position": "rear_right"}
        },
        {
          "name": "Bedroom 2",
          "x": 4650,
          "y": 4650,
          "width": 4350,
          "height": 5200,
          "type": "parent"
        },
        {
          "name": "Bathroom 2",
          "x": 4650,
          "y": 4650,
          "width": 1800,
          "height": 2400,
          "type": "child",
          "parent_id": "Bedroom 2",
          "placement": {"anchor_wall": "south", "position": "rear_left"}
        }
      ],
      "doors": [
        {"room": "Living Room",  "wall": "south", "offset": 2000, "width": 1200},
        {"room": "Kitchen",      "wall": "west",  "offset": 1500, "width": 900},
        {"room": "Bedroom 1",    "wall": "north", "offset": 2000, "width": 900},
        {"room": "Bathroom 1",   "wall": "north", "offset": 500,  "width": 750},
        {"room": "Closet 1",     "wall": "north", "offset": 300,  "width": 750},
        {"room": "Bedroom 2",    "wall": "north", "offset": 1500, "width": 900},
        {"room": "Bathroom 2",   "wall": "north", "offset": 500,  "width": 750}
      ],
      "windows": [
        {"room": "Living Room",  "wall": "west",  "offset": 1500, "width": 1500},
        {"room": "Kitchen",      "wall": "east",  "offset": 1000, "width": 1200},
        {"room": "Bedroom 1",    "wall": "west",  "offset": 1500, "width": 1200},
        {"room": "Bedroom 2",    "wall": "east",  "offset": 1500, "width": 1200}
      ]
    }
  ]
}
```

### Hierarchy Verification

- Bathroom 1 is `type: "child"` with `parent_id: "Bedroom 1"` ✓
- Bathroom 1 bounds (0, 4650, 1800, 2400) fit inside Bedroom 1 (0, 4650, 4500, 5200) ✓
- Closet 1 bounds (2000, 4650, 1200, 1500) fit inside Bedroom 1 (0, 4650, 4500, 5200) ✓
- Children area (1800×2400 + 1200×1500) × 1.5 = 9.18M < Parent area (4500×5200 = 23.4M) ✓
- Children doors open to parent (north wall → into bedroom), not to corridor ✓
- Parent rooms (Living, Kitchen, Bedroom 1, Bedroom 2) have doors to corridor ✓
- Only parents participate in row-packing; children coordinates are relative to parent
