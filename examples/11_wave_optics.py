"""Normal-incidence reflection and transmission through a lossless dielectric film."""

from __future__ import annotations

import numpy as np
from _stdio_case import Block, main

INDEX = 1.5
FILM, GAP, WIDTH = 200, 150, 80  # nm
LENGTH = 2 * GAP + FILM
WAVELENGTHS = tuple(range(800, 399, -50))  # nm, increasing frequency
LIMIT = 0.002  # absolute fraction, also at zero reflection


def reference(wavelength: int) -> float:
    """Airy reflectance of a lossless slab between identical vacuum half-spaces."""
    single = ((INDEX - 1) / (INDEX + 1)) ** 2
    phase = 2 * np.pi * INDEX * FILM / wavelength
    term = 4 * single * np.sin(phase) ** 2
    return float(term / ((1 - single) ** 2 + term))


def compare(real: np.ndarray, imag: np.ndarray, wavelength: int) -> dict:
    if not np.array_equal(real[:, :3], imag[:, :3]):
        raise ValueError("Mismatched field coordinates")
    x = real[:, 0]
    ey = real[:, 3] + 1j * imag[:, 3]
    # Unit incident amplitude at x=0. The exit medium has the same impedance.
    left = ey[np.isclose(x, 0, atol=1e-13, rtol=0)]
    right = ey[np.isclose(x, LENGTH * 1e-9, atol=1e-13, rtol=0)]
    if not left.size or not right.size:
        raise ValueError("Missing input or output plane")
    r = float(np.mean(abs(left - 1) ** 2))
    t = float(np.mean(abs(right) ** 2))
    ref = reference(wavelength)
    error = max(abs(r - ref), abs(t - (1 - ref)))
    balance = abs(r + t - 1)
    return {
        "R": r,
        "T": t,
        "R_ref": ref,
        "T_ref": 1 - ref,
        "max_error": error,
        "balance_error": balance,
        "status": "PASS" if error <= LIMIT and balance <= LIMIT else "FAIL",
    }


async def box(model: Block, tag: str, dim: int, axis: str, lo: int, hi: int, count: int):
    result = await model.tool(
        "selection_create",
        tag=tag,
        kind="Box",
        entity_dim=dim,
        params={
            "condition": "inside",
            f"{axis}min": f"{lo - 1}[nm]",
            f"{axis}max": f"{hi + 1}[nm]",
        },
    )
    ids = result["selection"]["matched_entities"]
    if model.live and (ids is None or len(ids) != count):
        raise ValueError(f"Expected {count} entities in {tag}, found {ids}")
    return {"mode": "named", "name": tag}


async def solve(model: Block):
    model.size = [v * 1e-9 for v in (LENGTH, WIDTH, WIDTH)]
    for i, (x, length) in enumerate(((0, GAP), (GAP, FILM), (GAP + FILM, GAP))):
        await model.tool(
            "geom_add_primitive",
            shape="Block",
            tag=f"layer{i}",
            properties={
                "size": [f"{v}[nm]" for v in (length, WIDTH, WIDTH)],
                "pos": [f"{x}[nm]", "0", "0"],
            },
        )
    geometry = await model.tool("geom_build")
    if model.live and geometry["entities"]["domains"] != 3:
        raise ValueError("Expected three contiguous layers")
    film = await box(model, "film", 3, "x", GAP, GAP + FILM, 1)
    for tag, n, selection in (("vacuum", 1, None), ("dielectric", INDEX, film)):
        await model.tool(
            "material_define",
            tag=tag,
            label=tag,
            selection=selection,
            properties={"RefractiveIndex.n": str(n), "RefractiveIndex.ki": "0"},
        )
    await model.tool("physics_add", tag="ewfd", interface="ElectromagneticWavesFrequencyDomain")
    # Default PEC on y faces and PMC on z faces preserve the y-polarized plane wave.
    source = {"IncidentField": "EField", "E0i": ["0", "1[V/m]", "0"]}
    for name, axis, pos, kind, props in (
        ("input", "x", 0, "Scattering", source),
        ("output", "x", LENGTH, "Scattering", {}),
        ("lower", "z", 0, "PerfectMagneticConductor", {}),
        ("upper", "z", WIDTH, "PerfectMagneticConductor", {}),
    ):
        await model.tool(
            "boundary_add",
            physics_tag="ewfd",
            feature_tag=name,
            feature_type=kind,
            dim=2,
            properties=props,
            selection=await box(model, f"sel_{name}", 2, axis, pos, pos, 1 if axis == "x" else 3),
        )
    mesh = await model.tool("mesh_build", hmax="20[nm]", hmin="2[nm]")
    await model.tool("model_preflight_check")
    wavelengths = WAVELENGTHS if model.live else WAVELENGTHS[:1]
    await model.tool(
        "study_solve",
        study_type="FrequencyDomain",
        step_params={"plist": " ".join(f"c_const/({w}[nm])" for w in wavelengths)},
    )
    for index, wavelength in enumerate(wavelengths, start=1):
        real = await model.field(f"real_{wavelength}nm", "real(ewfd.Ey)", "V/m", index)
        imag = await model.field(f"imag_{wavelength}nm", "imag(ewfd.Ey)", "V/m", index)
        checks = compare(real, imag, wavelength) if model.live else {"status": "MOCK_ONLY"}
        yield {
            "wavelength_nm": wavelength,
            "solution_index": index,
            "elements": mesh["mesh"]["num_elements"],
            "nodes": len(real),
            **checks,
        }


if __name__ == "__main__":
    raise SystemExit(main("wave_optics", solve, __doc__))
