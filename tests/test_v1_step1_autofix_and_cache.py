from backend.app.sequence_engine import _sequence_signature
from backend.app.models import AssemblyStep, StepPart


def _step(unit_id: str) -> AssemblyStep:
    return AssemblyStep(
        step_number=1, title="T", notes="", bom=[],
        parts=[StepPart(unit_id=unit_id, leaf_ids=[], part_no=unit_id, step_name="T",
                        node_type="part", center=[0, 0, 0], remove_dir=[0, 1, 0],
                        explode_dist=1)],
    )


def test_sequence_signature_and_step_boundaries():
    a = [_step("A"), _step("B")]
    b = [_step("B"), _step("A")]
    assert _sequence_signature(a) != _sequence_signature(b)
    assert _sequence_signature(a) == _sequence_signature(a)
