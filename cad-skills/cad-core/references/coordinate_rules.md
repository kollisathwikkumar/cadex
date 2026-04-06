# Coordinate Rules Reference

## Unit System

| Property     | Value                                   |
|--------------|-----------------------------------------|
| Unit         | Millimeters (mm)                        |
| Origin       | Bottom-left corner of building = (0, 0) |
| X-axis       | Left → Right (West → East)              |
| Y-axis       | Bottom → Top (South → North)            |
| Wall thickness | 150mm (default, domain may override)   |

## Conversion Table

| From   | To mm           | Example              |
|--------|-----------------|----------------------|
| Feet   | × 304.8         | 30 ft = 9144 mm      |
| Meters | × 1000          | 4.5 m = 4500 mm      |
| Inches | × 25.4          | 36 in = 914 mm       |

---

## Core Formulas

### Adjacent Room Placement (Horizontal)

```
room_B.x = room_A.x + room_A.width + wall_thickness
```

**Example:** Room A at x=0, width=4500, wall=150mm
→ Room B starts at x = 0 + 4500 + 150 = **4650**

### Adjacent Room Placement (Vertical — New Row)

```
new_row_y = previous_row_y + max_height_in_row + wall_thickness
```

**Example:** Row 0 at y=0, tallest room height=4500, wall=150mm
→ Row 1 starts at y = 0 + 4500 + 150 = **4650**

### Overlap Detection (Two Rooms A and B)

Rooms overlap if ALL four conditions are true:
```
A.x < B.x + B.width
B.x < A.x + A.width
A.y < B.y + B.height
B.y < A.y + A.height
```

**Example — NO overlap:**
- Room A: x=0, y=0, w=4500, h=4500 → bounds (0, 0) to (4500, 4500)
- Room B: x=4650, y=0, w=4350, h=3000 → bounds (4650, 0) to (9000, 3000)
- Check: A.x(0) < B.x+B.w(9000) ✓, B.x(4650) < A.x+A.w(4500) ✗ → NOT all true → no overlap ✓

**Example — OVERLAP detected:**
- Room A: x=0, y=0, w=4500, h=4500
- Room C: x=4000, y=0, w=4000, h=3000
- Check: 0 < 8000 ✓, 4000 < 4500 ✓, 0 < 3000 ✓, 0 < 4500 ✓ → ALL true → OVERLAP ✗

### Boundary Containment

```
room.x >= 0
room.y >= 0
room.x + room.width  <= total_width
room.y + room.height <= total_depth
```

### Multi-Floor Offset

```
offset_y = floor_number × (total_depth + 2000)
```

| Floor   | floor_number | offset_y (12000mm depth plot) |
|---------|-------------|-------------------------------|
| Ground  | 0           | 0                             |
| First   | 1           | 14000                         |
| Second  | 2           | 28000                         |
| Terrace | 3           | 42000                         |

---

## Door Offset Formula

For a door on a **north or south wall** (horizontal):
```
wall_length = room.width
offset + door_width < wall_length
offset >= 200  (min 200mm from corner)
```

For a door on an **east or west wall** (vertical):
```
wall_length = room.height
offset + door_width < wall_length
offset >= 200
```

**Example:** Room width=4500, door width=900
→ max offset = 4500 - 900 - 200 = **3400**
→ valid offset range: 200 to 3400

## Window Offset Formula

Same as door, but minimum 300mm from corners:
```
offset >= 300
offset + window_width < wall_length - 300
```
