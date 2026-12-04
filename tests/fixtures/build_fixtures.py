"""Deterministic synthetic CadQuery STEP fixtures for parser, solver, and migration tests."""

from __future__ import annotations

from pathlib import Path
import cadquery as cq

FIXTURES_DIR = Path(__file__).resolve().parent


def ensure_nested_wrapper_step(path: Path | None = None) -> Path:
    out = path or (FIXTURES_DIR / "nested_wrapper.step")
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)

    base = cq.Workplane("XZ").box(240, 160, 16)
    post_l = cq.Workplane("XZ").box(20, 20, 120)
    post_r = cq.Workplane("XZ").box(20, 20, 120)
    sub_plate = cq.Workplane("XZ").box(200, 140, 10)
    sub_cap = cq.Workplane("XZ").box(60, 40, 14)

    sub = cq.Assembly(name="SUB_TOP_1.STEP")
    sub.add(sub_plate, name="TOP_PLATE_1.STEP", loc=cq.Location((0, 0, 0)))
    sub.add(sub_cap, name="TOP_CAP_1.STEP", loc=cq.Location((0, 12, 0)))

    inner = cq.Assembly(name="Wrapped_Machine.STEP")
    inner.add(base, name="BASE_100", loc=cq.Location((0, 8, 0)))
    inner.add(post_l, name="POST_L_1", loc=cq.Location((-90, 76, 0)))
    inner.add(post_r, name="POST_R_1", loc=cq.Location((90, 76, 0)))
    inner.add(sub, name="SUB_TOP_1.STEP", loc=cq.Location((0, 141, 0)))

    root = cq.Assembly(name="Root_Wrapper_Asm")
    root.add(inner, name="Wrapped_Machine.STEP", loc=cq.Location((0, 0, 0)))
    root.save(str(out))
    return out


def ensure_thin_panel_box_step(path: Path | None = None) -> Path:
    out = path or (FIXTURES_DIR / "thin_panel_box.step")
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)

    base = cq.Workplane("XZ").box(300, 200, 12)
    wall_f = cq.Workplane("XZ").box(300, 1.5, 180)
    wall_b = cq.Workplane("XZ").box(300, 1.5, 180)
    wall_l = cq.Workplane("XZ").box(1.5, 200, 180)
    wall_r = cq.Workplane("XZ").box(1.5, 200, 180)
    top = cq.Workplane("XZ").box(300, 200, 1.5)

    asm = cq.Assembly(name="Thin_Panel_Box")
    asm.add(base, name="BASE_PLATE", loc=cq.Location((0, 6, 0)))
    asm.add(wall_f, name="PANEL_FRONT", loc=cq.Location((0, 102, 100.75)))
    asm.add(wall_b, name="PANEL_REAR", loc=cq.Location((0, 102, -100.75)))
    asm.add(wall_l, name="PANEL_LEFT", loc=cq.Location((-150.75, 102, 0)))
    asm.add(wall_r, name="PANEL_RIGHT", loc=cq.Location((150.75, 102, 0)))
    asm.add(top, name="PANEL_TOP", loc=cq.Location((0, 192.75, 0)))
    asm.save(str(out))
    return out


def ensure_hollow_frame_interior_step(path: Path | None = None) -> Path:
    out = path or (FIXTURES_DIR / "hollow_frame_interior.step")
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)

    # Hollow perimeter frame (open along +Z / -Z front-back and open interior cavity)
    outer = cq.Workplane("XY").box(320, 240, 180)
    inner_cut = cq.Workplane("XY").box(280, 200, 180)
    frame = outer.cut(inner_cut)

    shelf = cq.Workplane("XY").box(260, 10, 140)
    block = cq.Workplane("XY").box(60, 40, 60).faces(">Z").workplane().hole(16.4, 8.0)
    pin = cq.Workplane("XY").circle(8).extrude(50)

    asm = cq.Assembly(name="Hollow_Frame_Interior")
    asm.add(frame, name="FRAME_MAIN", loc=cq.Location((0, 120, 0)))
    asm.add(shelf, name="INNER_SHELF", loc=cq.Location((0, 100, 0)))
    asm.add(block, name="INNER_BLOCK", loc=cq.Location((0, 125, 0)))
    asm.add(pin, name="FASTENER_PIN", loc=cq.Location((0, 125, 25)))
    asm.save(str(out))
    return out


def ensure_z_up_tower_step(path: Path | None = None) -> Path:
    out = path or (FIXTURES_DIR / "z_up_tower.step")
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)

    # Stacked vertically along +Z (standard Z-up CAD export)
    foot = cq.Workplane("XY").box(260, 220, 20)
    col = cq.Workplane("XY").box(80, 80, 300)
    head = cq.Workplane("XY").box(180, 140, 40)

    asm = cq.Assembly(name="Z_Up_Tower")
    asm.add(foot, name="TOWER_BASE", loc=cq.Location((0, 0, 10)))
    asm.add(col, name="TOWER_COLUMN", loc=cq.Location((0, 0, 170)))
    asm.add(head, name="TOWER_CAP", loc=cq.Location((0, 0, 340)))
    asm.save(str(out))
    return out


def ensure_all_fixtures() -> dict[str, Path]:
    return {
        "nested_wrapper": ensure_nested_wrapper_step(),
        "thin_panel_box": ensure_thin_panel_box_step(),
        "hollow_frame_interior": ensure_hollow_frame_interior_step(),
        "z_up_tower": ensure_z_up_tower_step(),
    }


if __name__ == "__main__":
    for name, p in ensure_all_fixtures().items():
        print(f"Generated {name}: {p}")
