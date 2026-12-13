"""Offline checks for explicit datasets, sample indices and nodal alignment."""

import csv
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

from comsol_mcp.backends.live import LiveBackend, _LiveModelState
from comsol_mcp.backends.mock import MockBackend
from comsol_mcp.codegen import ScriptRecorder
from comsol_mcp.config import ComsolMcpConfig
from comsol_mcp.spatial import synthesize_mock_boundaries


@pytest.fixture
def live(tmp_path: Path) -> LiveBackend:
    backend = LiveBackend(ComsolMcpConfig(workspace_dir=tmp_path))
    model = MagicMock()
    datasets, solvers = [], {}
    for number in (1, 2, 3):
        node, sol = MagicMock(), MagicMock()
        node.type.return_value = "Solution"
        node.tag.return_value = f"dset{number}"
        node.property.return_value = f"sol{number}"
        sol.study.return_value = f"std{number}"
        sol.isEmpty.return_value = number == 3
        info = sol.getSolutioninfo.return_value
        info.getOuterSolnum.return_value = []
        info.getSolnum.return_value = [1, 2] if number == 2 else [1]
        datasets.append(node)
        solvers[f"sol{number}"] = sol
    model.__truediv__.return_value = datasets
    group = MagicMock()
    group.tags.return_value = list(solvers)
    model.java.sol.side_effect = lambda tag=None: solvers[tag] if tag else group

    def evaluate(names, units, *, dataset, inner):
        fields = {
            "x": [[0, 1], [1, 0]],
            "y": [0, 0],
            "T": [[1, 2], [3, 4]],
            "complex": [3 + 4j, 5 + 12j],
            "scalar": 4,
            "bad": [1, 2, 3],
            "empty": [],
        }
        assert names[1:] == ["x", "y"]
        assert units is None or units[1:] == ["m", "m"]
        arrays = [np.asarray(fields[name]) for name in names]
        if dataset is datasets[0] or inner:
            index = inner[0] - 1 if inner else 0
            return [arr[index] if arr.ndim == 2 else arr for arr in arrays]
        return arrays

    model.evaluate.side_effect = evaluate
    backend._models["bar"] = _LiveModelState(
        "bar",
        "bar",
        2,
        "comp1",
        "geom1",
        ScriptRecorder("bar"),
        solved=True,
        studies=[{"study_tag": "std2", "study_type": "Transient"}],
        pymodel=model,
    )
    return backend


def test_moving_nodes_and_values_use_same_sample(live: LiveBackend, tmp_path: Path) -> None:
    data = live.field_evaluate("bar", "T", points=[[0, 0]])["data"]
    assert (data["study_tag"], data["dataset_tag"], data["solution_index"]) == ("std2", "dset2", 2)
    probe = data["probes"][0]
    assert probe["nearest_node"] == 1 and probe["value"] == 4
    assert probe["time_series"] == [2, 4]
    path = tmp_path / "points.csv"
    for index, expected in [
        (None, [["1", "0", "3"], ["0", "0", "4"]]),
        (1, [["0", "0", "1"], ["1", "0", "2"]]),
    ]:
        result = live.result_export("bar", "T", str(path), "csv", solution_index=index)
        assert result["ok"], result
        assert result["data"]["solution_index"] == (index or 2)
        with path.open(newline="") as stream:
            assert list(csv.reader(stream))[1:] == expected


def test_reopened_studies_require_explicit_selection(live: LiveBackend) -> None:
    state = live._models["bar"]
    state.studies = [{"study_tag": "std2", "study_type": "loaded"}]
    rows = live.model_inspect("bar")["data"]["tree"]["solution_datasets"]
    assert [d["dataset_tag"] for d in rows] == ["dset1", "dset2"]
    assert not live.field_evaluate("bar", "T")["ok"]
    assert not live.field_evaluate("bar", "T", dataset_tag="dset3")["ok"]
    state.pymodel.evaluate.assert_not_called()
    result = live.field_evaluate("bar", "T", dataset_tag="dset1")
    assert result["data"]["stats"]["max"] == 2
    assert result["data"]["solution_tag"] == "sol1"


@pytest.mark.parametrize("expr", ["complex", "scalar", "empty", "bad"])
def test_bad_field_returns_error_and_preserves_file(
    live: LiveBackend, tmp_path: Path, expr: str
) -> None:
    path = tmp_path / "existing.csv"
    path.write_text("keep")
    result = live.field_evaluate("bar", expr)
    assert not result["ok"]
    if expr == "complex":
        assert "abs()" in result["errors"][0]
    assert not live.result_export("bar", expr, str(path), "csv")["ok"]
    assert path.read_text() == "keep"


@pytest.mark.parametrize("index", [-1, 0, True, 4])
def test_invalid_index(live: LiveBackend, index: int) -> None:
    assert not live.field_evaluate("bar", "T", solution_index=index)["ok"]
    live._models["bar"].pymodel.evaluate.assert_not_called()
    mock = MockBackend()
    mid = mock.model_create("Test")["data"]["model_id"]
    mock._models[mid].solved = True
    assert not mock.field_evaluate(mid, "T", solution_index=index)["ok"]


def test_multiple_outer_solutions_cannot_silently_pick_a_sweep_case(live: LiveBackend) -> None:
    model = live._models["bar"].pymodel
    model.java.sol("sol2").getSolutioninfo().getOuterSolnum.return_value = [1, 2]
    result = live.field_evaluate("bar", "T", solution_index=1)
    assert not result["ok"] and "outer solutions" in result["errors"][0]
    model.evaluate.assert_not_called()


def test_invalid_probe_never_silently_moves_to_another_node(live: LiveBackend) -> None:
    for point in ([0], [0, 0, 0], [0, np.nan]):
        assert not live.field_evaluate("bar", "T", points=[point])["ok"]


def test_microscale_boundary_measure_is_preserved() -> None:
    faces = synthesize_mock_boundaries([0.0, 60e-6] * 3, 3)
    for face in faces:
        assert face["measure"] == pytest.approx(3.6e-9, abs=1e-20)


def test_multistep_study_prefers_primary_over_store_solution(tmp_path: Path) -> None:
    backend = LiveBackend(ComsolMcpConfig(workspace_dir=tmp_path))
    model = MagicMock()
    datasets, solvers = [], {}
    feat_group = MagicMock()
    for number in (1, 2):
        node, sol = MagicMock(), MagicMock()
        node.type.return_value = "Solution"
        node.tag.return_value = f"dset{number}"
        node.property.return_value = f"sol{number}"
        sol.study.return_value = "std1"
        sol.isEmpty.return_value = False
        info = sol.getSolutioninfo.return_value
        info.getOuterSolnum.return_value = []
        info.getSolnum.return_value = [1]
        if number == 1:
            feat_group.tags.return_value = ["su1"]
            su1 = MagicMock()
            su1.getType.return_value = "StoreSolution"
            su1.getString.return_value = "sol2"
            sol.feature.side_effect = (
                lambda ftag=None, _fg=feat_group, _su1=su1: _fg if ftag is None else _su1
            )
        else:
            sol.feature.return_value.tags.return_value = []
        datasets.append(node)
        solvers[f"sol{number}"] = sol

    model.__truediv__.return_value = datasets
    group = MagicMock()
    group.tags.return_value = list(solvers)
    model.java.sol.side_effect = lambda tag=None: solvers[tag] if tag else group

    def evaluate(names, units, *, dataset, inner):
        val = [1.0, 2.0] if dataset is datasets[0] else [0.1, 0.2]
        return [np.asarray(val), np.asarray([0.0, 1.0]), np.asarray([0.0, 0.0])]

    model.evaluate.side_effect = evaluate
    backend._models["m"] = _LiveModelState(
        "m",
        "m",
        2,
        "comp1",
        "geom1",
        ScriptRecorder("m"),
        solved=True,
        studies=[{"study_tag": "std1", "study_type": "Stationary"}],
        pymodel=model,
    )

    rows = backend.model_inspect("m")["data"]["tree"]["solution_datasets"]
    assert rows == [
        {"dataset_tag": "dset1", "solution_tag": "sol1", "study_tag": "std1"},
        {"dataset_tag": "dset2", "solution_tag": "sol2", "study_tag": "std1", "stored": True},
    ]

    primary = backend.field_evaluate("m", "T")
    assert primary["ok"] is True and primary["data"]["dataset_tag"] == "dset1"
    assert primary["data"]["stats"]["max"] == pytest.approx(2.0)

    stored = backend.field_evaluate("m", "T", dataset_tag="dset2")
    assert stored["ok"] is True and stored["data"]["dataset_tag"] == "dset2"
    assert stored["data"]["stats"]["max"] == pytest.approx(0.2)

    feat_group.tags.return_value = []
    ambiguous = backend.field_evaluate("m", "T")
    assert ambiguous["ok"] is False
