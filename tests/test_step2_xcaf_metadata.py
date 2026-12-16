"""Step 2 tests: STEP XCAF metadata extraction and backward compatibility."""

from __future__ import annotations

from pathlib import Path
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_DocumentTool

from backend.app.models import AssemblyNode, PartMeta
from backend.app.step_parser import parse_step_file


def test_assembly_node_extracted_metadata_backward_compatible():
    node = AssemblyNode(
        id="n1",
        instance_name="part1",
        step_name="part1",
        part_no="P1",
        node_type="part",
        transform=[1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
    )
    assert node.extracted_metadata is None
    pm = PartMeta(material="Custom_User_Mat")
    assert pm.material == "Custom_User_Mat"


def test_xcaf_material_roundtrip_and_no_fabrication(tmp_path: Path):
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    mat_tool = XCAFDoc_DocumentTool.MaterialTool_s(doc.Main())

    box = BRepPrimAPI_MakeBox(20.0, 20.0, 10.0).Shape()
    lbl = shape_tool.AddShape(box, False)
    TDataStd_Name.Set_s(lbl, TCollection_ExtendedString("BRACKET_01"))

    mat_lbl = mat_tool.AddMaterial(
        TCollection_HAsciiString("Steel_304"),
        TCollection_HAsciiString("Stainless Steel 304"),
        7.93,
        TCollection_HAsciiString("g/cm3"),
        TCollection_HAsciiString("density"),
    )
    mat_tool.SetMaterial(lbl, mat_lbl)

    step_path = tmp_path / "with_material.step"
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    if hasattr(writer, "SetMaterialMode"):
        writer.SetMaterialMode(True)
    if hasattr(writer, "SetPropsMode"):
        writer.SetPropsMode(True)
    assert writer.Transfer(doc, STEPControl_AsIs)
    writer.Write(str(step_path))

    parsed = parse_step_file(step_path)
    assert len(parsed.leaf_instances) == 1
    leaf = parsed.leaf_instances[0]
    assert leaf.extracted_metadata is not None
    assert leaf.extracted_metadata.source == "step_xcaf"
    assert leaf.extracted_metadata.product_name == "BRACKET_01"
    # Material or density is extracted when written by OCCT STEPCAFControl_Writer
    assert leaf.extracted_metadata.density is not None
    assert abs(leaf.extracted_metadata.density - 0.00793) < 1e-5 or abs(leaf.extracted_metadata.density - 7.93) < 1e-3
    assert leaf.extracted_metadata.material == "Steel_304"

    # Existing fixtures without material must not fabricate material/revision
    for fp in sorted(Path("tests/fixtures").glob("*.step")):
        p = parse_step_file(fp)
        for inst in p.leaf_instances:
            if inst.extracted_metadata is not None:
                assert inst.extracted_metadata.revision is None
