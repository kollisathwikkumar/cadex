# Window Standards Reference

## Window Types

| Type        | Width (mm) | Height (mm) | Sill Height (mm) | Use Case                    |
|-------------|-----------|-------------|-------------------|-----------------------------|
| Standard    | 1200      | 1200        | 900               | Bedrooms, living rooms      |
| Large       | 1500      | 1500        | 600               | Living rooms, master bedroom|
| Ventilator  | 600       | 450         | 2100              | Bathrooms, toilets          |
| Bathroom    | 600       | 450         | 2100              | Bathrooms, kitchens         |

## Placement Rules

1. Windows MUST be on **EXTERIOR walls** — walls that face the building boundary.
2. `wall` MUST be one of: `north`, `south`, `east`, `west`.
3. `offset` is the distance from the LEFT side (for north/south walls) or
   BOTTOM side (for east/west walls) to the window start.
4. `offset + window_width` MUST be LESS than the wall length.
5. Leave at least **300mm** from corners.
6. Every **habitable room** (bedroom, living, study) MUST have at least one window.
7. Window area should be at least **1/10th of room floor area** per NBC.
8. Kitchens MUST have a window or exhaust opening.
9. Bathrooms should have at least a ventilator window.

## Offset Calculation

### For North/South Walls (horizontal)

```
wall_length = room.width
valid_offset_range: 300 to (wall_length - window_width - 300)
```

**Example:** Room width = 4500mm, window width = 1200mm
- Min offset: 300
- Max offset: 4500 - 1200 - 300 = 3000
- Center offset: (4500 - 1200) / 2 = 1650

### For East/West Walls (vertical)

```
wall_length = room.height
valid_offset_range: 300 to (wall_length - window_width - 300)
```

## NBC Minimum Window Area Calculation

```
min_window_area = room.width × room.height / 10
```

**Example:** Room 4500 × 5000 = 22,500,000 mm²
- Min window area = 2,250,000 mm²
- A 1500 × 1500 window = 2,250,000 mm² → exactly meets minimum

For rooms with multiple windows, sum their areas:
```
total_window_area = Σ (window.width × window.height)
```

## Exterior Wall Identification

A wall is exterior if the room's edge aligns with the building boundary:

| Wall   | Condition for Exterior                     |
|--------|--------------------------------------------|
| South  | `room.y == 0`                              |
| North  | `room.y + room.height == total_depth`      |
| West   | `room.x == 0`                              |
| East   | `room.x + room.width == total_width`       |

Windows MUST be placed on walls meeting these conditions. Interior rooms
without exterior walls should rely on ventilators or courtyard openings.
