"""Exercise both live and exported study logic without launching a JVM."""

from unittest.mock import MagicMock

import pytest

from comsol_mcp.backends.live import LiveBackend, _LiveModelState
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.codegen import ScriptRecorder


def test_mock_rejects_type_change_without_recording_a_false_solve() -> None:
    backend = MockBackend()
    mid = backend.model_create("Test")["data"]["model_id"]
    assert backend.geom_add_primitive(mid, "Block", "blk1", {})["ok"]
    assert backend.geom_build(mid)["ok"]
    assert backend.mesh_build(mid)["ok"]
    assert backend.study_solve(mid)["ok"]
    assert backend.study_solve(mid)["ok"]
    before = backend.get_model_script(mid)
    result = backend.study_solve(mid, study_type="Transient")
    assert not result["ok"] and "new study_tag" in result["errors"][0]
    assert backend.get_model_script(mid) == before
    assert backend.get_model_tree(mid)["solved"]
    assert backend.study_solve(mid, "std2", "FrequencyDomain")["ok"]
    assert "std.create('step1', 'Frequency')" in backend.get_model_script(mid)


def _fixture(
    steps: list[str], existing_type: str, active: bool = True
) -> tuple[MagicMock, MagicMock, MagicMock, MagicMock]:
    model = MagicMock()
    study = model.java.study.return_value
    study.tags.return_value = ["std1"]
    step = study.feature.return_value
    step.tags.return_value = steps
    step.getType.return_value = existing_type
    step.isActive.return_value = active
    other_node, node = MagicMock(), MagicMock()
    other_node.tag.return_value = "other"
    node.tag.return_value = "std1"
    model.__truediv__.return_value = [other_node, node]
    return model, study, step, node


def _run(model: MagicMock, replay: bool, expected_error: str = "new study_tag") -> bool:
    recorder = ScriptRecorder("Test")
    params = {"plist": "1000"}
    if replay:
        start = len(recorder.lines)
        recorder.record_study_solve("std1", "FrequencyDomain", params)
        code = "\n".join(recorder.lines[start:])
        try:
            exec(code, {"j": model.java, "pymodel": model})
        except ValueError as exc:
            assert expected_error in str(exc)
            return False
        return True

    backend = LiveBackend()
    backend._import_comsol = lambda: (None, None)
    state = _LiveModelState(
        "mid",
        "Test",
        3,
        "comp1",
        "geom1",
        recorder,
        mesh={"built": True},
        solved=True,
        pymodel=model,
    )
    backend._models["mid"] = state
    before = recorder.render()
    result = backend.study_solve("mid", "std1", "FrequencyDomain", params)
    if not result["ok"]:
        assert expected_error in result["errors"][0]
        assert not state.studies and recorder.render() == before
        assert state.solved
        return False
    assert result["data"]["study_type"] == "FrequencyDomain"
    return True


@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize(
    "tags,kind,active",
    [
        (["step1"], "Stationary", True),
        (["time"], "Transient", True),
        (["step1", "freq"], "Frequency", True),
        (["freq"], "Frequency", False),
    ],
)
def test_incompatible_study_is_untouched(
    replay: bool, tags: list[str], kind: str, active: bool
) -> None:
    model, study, step, _ = _fixture(tags, kind, active)
    assert not _run(model, replay)
    study.label.assert_not_called()
    study.create.assert_not_called()
    step.set.assert_not_called()
    model.solve.assert_not_called()


@pytest.mark.parametrize("replay", [False, True])
def test_single_custom_step_is_reused_by_tag(replay: bool) -> None:
    model, study, step, node = _fixture(["freq"], "Frequency")
    assert _run(model, replay)
    study.label.assert_not_called()
    study.create.assert_not_called()
    study.feature.assert_any_call("freq")
    step.set.assert_called_once_with("plist", "1000")
    model.solve.assert_called_once_with(node)


@pytest.mark.parametrize("replay", [False, True])
def test_missing_mph_node_cannot_solve_an_unrelated_study(replay: bool) -> None:
    model, study, step, _ = _fixture(["freq"], "Frequency")
    model.__truediv__.return_value = model.__truediv__.return_value[:1]
    assert not _run(model, replay, "Cannot resolve study")
    study.create.assert_not_called()
    step.set.assert_not_called()
    model.solve.assert_not_called()


@pytest.mark.parametrize("replay", [False, True])
@pytest.mark.parametrize("existing", [False, True])
def test_empty_study_uses_java_frequency_type(replay: bool, existing: bool) -> None:
    model, study, _, node = _fixture([], "")
    if not existing:
        container = MagicMock()
        container.tags.return_value = []
        container.create.return_value = study
        model.java.study.return_value = container
    assert _run(model, replay)
    if existing:
        study.label.assert_not_called()
    else:
        study.label.assert_called_once_with("std1")
    study.create.assert_called_once_with("step1", "Frequency")
    model.solve.assert_called_once_with(node)
