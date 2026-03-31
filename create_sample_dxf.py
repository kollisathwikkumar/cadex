"""
Sample DXF Generator — Creates a test DXF file with intentional design errors
for demonstrating CADX validation capabilities.

Run: python create_sample_dxf.py
"""

import os
import ezdxf


def create_sample_dxf(output_path: str = "sample_drawings/test_house.dxf"):
    """Create a DXF with intentional errors for validation testing."""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    doc = ezdxf.new("R2018")
    msp = doc.modelspace()

    # ------------------------------------------------------------------
    # Create layers
    # ------------------------------------------------------------------
    doc.layers.add("WALLS", color=7)
    doc.layers.add("DOORS", color=3)
    doc.layers.add("WINDOWS", color=5)
    doc.layers.add("ROOMS", color=8)
    doc.layers.add("TEXT", color=7)
    doc.layers.add("DIMENSIONS", color=2)
    # Intentional: Missing STAIRS layer (validation should flag this)
    # Intentional: Bad layer name
    doc.layers.add("my walls backup", color=1)  # Invalid naming convention

    # ------------------------------------------------------------------
    # Ground Floor Plan (with intentional errors)
    # ------------------------------------------------------------------

    # Room 1: Living Room — correct (5000 x 4000 = 20 m²)
    msp.add_lwpolyline(
        [(0, 0), (5000, 0), (5000, 4000), (0, 4000)],
        close=True,
        dxfattribs={"layer": "ROOMS"},
    )
    msp.add_text("Living Room", dxfattribs={"layer": "TEXT", "height": 150}).set_placement((1500, 2000))

    # Walls for living room
    msp.add_line((0, 0), (5000, 0), dxfattribs={"layer": "WALLS"})
    msp.add_line((5000, 0), (5000, 4000), dxfattribs={"layer": "WALLS"})
    msp.add_line((5000, 4000), (0, 4000), dxfattribs={"layer": "WALLS"})
    msp.add_line((0, 0), (0, 4000), dxfattribs={"layer": "WALLS"})

    # Room 2: Kitchen — correct (3500 x 3000 = 10.5 m²)
    msp.add_lwpolyline(
        [(5200, 0), (8700, 0), (8700, 3000), (5200, 3000)],
        close=True,
        dxfattribs={"layer": "ROOMS"},
    )
    msp.add_text("Kitchen", dxfattribs={"layer": "TEXT", "height": 150}).set_placement((6200, 1500))

    # Walls for kitchen
    msp.add_line((5200, 0), (8700, 0), dxfattribs={"layer": "WALLS"})
    msp.add_line((8700, 0), (8700, 3000), dxfattribs={"layer": "WALLS"})
    msp.add_line((8700, 3000), (5200, 3000), dxfattribs={"layer": "WALLS"})
    msp.add_line((5200, 0), (5200, 3000), dxfattribs={"layer": "WALLS"})

    # ERROR 1: Room 3 — TOO SMALL (2000 x 2000 = 4 m², below 9.5 m² min)
    msp.add_lwpolyline(
        [(0, 4200), (2000, 4200), (2000, 6200), (0, 6200)],
        close=True,
        dxfattribs={"layer": "ROOMS"},
    )
    msp.add_text("Store Room", dxfattribs={"layer": "TEXT", "height": 150}).set_placement((400, 5200))

    # Walls for store room
    msp.add_line((0, 4200), (2000, 4200), dxfattribs={"layer": "WALLS"})
    msp.add_line((2000, 4200), (2000, 6200), dxfattribs={"layer": "WALLS"})
    msp.add_line((2000, 6200), (0, 6200), dxfattribs={"layer": "WALLS"})
    msp.add_line((0, 4200), (0, 6200), dxfattribs={"layer": "WALLS"})

    # ERROR 2: UNCLOSED POLYLINE — Bedroom boundary not closed
    msp.add_lwpolyline(
        [(5200, 3200), (8700, 3200), (8700, 6200), (5200, 6200)],
        close=False,  # INTENTIONAL: not closed
        dxfattribs={"layer": "ROOMS"},
    )
    msp.add_text("Bedroom 1", dxfattribs={"layer": "TEXT", "height": 150}).set_placement((6200, 4700))

    # ERROR 3: OVERLAPPING WALLS — Two walls intersect incorrectly
    msp.add_line((2200, 4200), (6000, 4200), dxfattribs={"layer": "WALLS"})  # horizontal wall
    msp.add_line((3000, 3800), (3000, 5000), dxfattribs={"layer": "WALLS"})  # vertical wall crossing
    # The above two walls overlap at (3000, 4200) — this should be a T-junction, not overlap

    # ERROR 4: WALL THICKNESS too thin — parallel walls only 80mm apart
    msp.add_line((9000, 0), (9000, 6200), dxfattribs={"layer": "WALLS"})
    msp.add_line((9080, 0), (9080, 6200), dxfattribs={"layer": "WALLS"})  # 80mm gap — too thin

    # ERROR 5: Entity on wrong layer — door on "my walls backup" layer
    msp.add_arc(
        center=(2000, 0), radius=900,
        start_angle=0, end_angle=90,
        dxfattribs={"layer": "my walls backup"},  # Wrong layer!
    )

    # Correct doors
    msp.add_arc(
        center=(1500, 0), radius=900,
        start_angle=0, end_angle=90,
        dxfattribs={"layer": "DOORS"},
    )
    msp.add_arc(
        center=(6000, 0), radius=900,
        start_angle=0, end_angle=90,
        dxfattribs={"layer": "DOORS"},
    )

    # Some windows
    msp.add_line((0, 1500), (-50, 1500), dxfattribs={"layer": "WINDOWS"})
    msp.add_line((0, 2700), (-50, 2700), dxfattribs={"layer": "WINDOWS"})
    msp.add_line((6500, 3000), (6500, 3050), dxfattribs={"layer": "WINDOWS"})
    msp.add_line((7500, 3000), (7500, 3050), dxfattribs={"layer": "WINDOWS"})

    # ERROR 6: Dimension text override doesn't match (says 6000 but actual is 5000)
    dim = msp.add_linear_dim(
        base=(0, -500),
        p1=(0, 0),
        p2=(5000, 0),
        dxfattribs={"layer": "DIMENSIONS"},
    )
    dim.set_text("6000")  # INTENTIONAL: override says 6000, actual is 5000
    dim.render()

    # Correct dimension
    dim2 = msp.add_linear_dim(
        base=(5200, -500),
        p1=(5200, 0),
        p2=(8700, 0),
        dxfattribs={"layer": "DIMENSIONS"},
    )
    dim2.render()

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------
    doc.saveas(output_path)
    print(f"Sample DXF created: {output_path}")
    print()
    print("INTENTIONAL ERRORS embedded:")
    print("  1. Room too small (Store Room = 4 m², min = 9.5 m²)")
    print("  2. Unclosed polyline (Bedroom 1 boundary)")
    print("  3. Overlapping walls (intersection at 3000, 4200)")
    print("  4. Wall too thin (80mm gap at x=9000)")
    print("  5. Entity on wrong layer (door arc on 'my walls backup')")
    print("  6. Dimension mismatch (shows 6000, actual is 5000)")
    print("  7. Missing STAIRS layer")
    print("  8. Invalid layer name ('my walls backup')")
    return output_path


if __name__ == "__main__":
    create_sample_dxf()
