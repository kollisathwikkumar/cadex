# Door Standards Reference

## Door Types

| Type           | Standard Width | Min Width | Notes                        |
|----------------|---------------|-----------|------------------------------|
| Main Entrance  | 1200 mm       | 1000 mm   | Double leaf preferred        |
| Room Door      | 900 mm        | 800 mm    | Standard single leaf         |
| Bathroom Door  | 750 mm        | 600 mm    | Should open outward          |
| Balcony Door   | 900 mm        | 800 mm    | Sliding or french style      |
| Internal Door  | 900 mm        | 750 mm    | Between connected rooms      |

## Placement Rules

1. Doors MUST be placed on existing walls of the room they belong to.
2. `wall` MUST be one of: `north`, `south`, `east`, `west`.
3. `offset` is the distance from the LEFT side (for north/south walls) or
   BOTTOM side (for east/west walls) of the wall to the start of the door opening.
4. `offset + door_width` MUST be LESS than the wall length.
5. Leave at least **200mm** from corners.
6. Do NOT place doors on exterior walls UNLESS it is an entrance.
7. Every room MUST have at least one door (except balconies/terraces which may
   use room-to-room openings).
8. Doors should face corridors, hallways, or connecting rooms — not dead walls.
9. Bathroom doors should open outward or use 750mm width.

## Offset Calculation

### For North/South Walls (horizontal)

```
wall_length = room.width
valid_offset_range: 200 to (wall_length - door_width - 200)
```

**Example:** Room width = 4500mm, door width = 900mm
- Min offset: 200
- Max offset: 4500 - 900 - 200 = 3400
- Center offset: (4500 - 900) / 2 = 1800

### For East/West Walls (vertical)

```
wall_length = room.height
valid_offset_range: 200 to (wall_length - door_width - 200)
```

**Example:** Room height = 3600mm, door width = 900mm
- Min offset: 200
- Max offset: 3600 - 900 - 200 = 2500
- Center offset: (3600 - 900) / 2 = 1350

## Domain-Specific Door Requirements

| Domain     | Special Requirements                                      |
|------------|----------------------------------------------------------|
| Hospital   | ICU/OT: double-leaf 1500mm+ for gurney access            |
| Hospital   | ER: at least 2 entry points                               |
| Warehouse  | Loading dock: roller shutter 3000mm+                      |
| Office     | Conference: solid doors for sound isolation                |
| Office     | Open workspace: wide openings 1500mm+                     |
| School     | Labs: minimum 1500mm wide                                 |
| School     | Auditorium: double-leaf 2000mm+                           |
| Restaurant | Kitchen: service door (not main entrance)                 |
| Retail     | Loading area: service door 2000mm+                        |
| Gym        | Studios: doors for sound isolation                        |
| Gym        | Sauna: heavy insulated door                               |
