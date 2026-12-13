"""Isothermal hydrogen SOFC patch with fixed gas activities and two surface reactions.

Use --live for a stationary voltage sweep and independent 1D polarization checks.
The saved model contains the final operating point. Parameters are illustrative.
"""

from __future__ import annotations

from math import asinh, log, sqrt

import numpy as np
from _stdio_case import Block, main

THICKNESS, WIDTH = 100e-6, 400e-6  # m
TEMP, SIGMA = 1073.15, 3.0  # K, S/m
I0_A, I0_C = 5000, 2000  # A/m^2
E_STD = 0.98  # V, assumed standard potential at TEMP
H2, STEAM, O2 = 0.9, 0.1, 0.21  # partial pressures divided by reference pressure
RT_F = 8.314462618 * TEMP / 96485.33212
OCV = E_STD + RT_F / 2 * log(H2 * sqrt(O2) / STEAM)
VOLTAGES = (OCV, 1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4)
PHI_LIMIT = 1e-4  # V


def current_ref(voltage: float) -> float:
    """Invert the sum of the two symmetric activation losses and ohmic drop."""
    low, high = 0.0, (OCV - voltage) * SIGMA / THICKNESS
    for _ in range(70):
        j = (low + high) / 2
        activation = RT_F * (asinh(j / (2 * I0_A)) + asinh(j / (2 * I0_C)))
        if activation + j * THICKNESS / SIGMA < OCV - voltage:
            low = j
        else:
            high = j
    return (low + high) / 2


def compare(phi: np.ndarray, current: np.ndarray, voltage: float) -> dict:
    ref = current_ref(voltage)
    expected = -RT_F * asinh(ref / (2 * I0_A)) - ref * phi[:, 0] / SIGMA
    phi_error = float(np.max(np.abs(phi[:, 3] - expected)))
    j_error = float(np.max(np.abs(current[:, 3] - ref)))
    j_limit = max(1.0, 0.001 * ref)
    # Current is uniform for equipotential faces and insulated sides.
    j = float(current[:, 3].mean())
    return {
        "status": "PASS" if phi_error <= PHI_LIMIT and j_error <= j_limit else "FAIL",
        "j_A_m2": j,
        "j_ref_A_m2": ref,
        "power_W_m2": voltage * j,
        "max_j_error_A_m2": j_error,
        "j_limit_A_m2": j_limit,
        "max_phi_error_V": phi_error,
        "phi_limit_V": PHI_LIMIT,
    }


async def solve(model: Block):
    await model.tool(
        "param_set",
        params={
            "Tcell": f"{TEMP}[K]",
            "Estd": f"{E_STD}[V]",
            "aH2": str(H2),
            "aSteam": str(STEAM),
            "aO2": str(O2),
            "Erev": "Estd+R_const*Tcell/(2*F_const)*log(aH2*sqrt(aO2)/aSteam)",
            "Vcell": "Erev",
        },
    )
    await model.build(THICKNESS, WIDTH)
    await model.tool(
        "material_define",
        tag="oxide",
        label="Dense oxide electrolyte",
        properties={"sigmal": f"{SIGMA}[S/m]"},
    )
    await model.tool("physics_add", tag="cd", interface="SecondaryCurrentDistribution")
    await model.tool(
        "boundary_add",
        physics_tag="cd",
        feature_tag="oxide1",
        feature_type="Electrolyte",
        selection={"mode": "all"},
        dim=3,
        properties={
            "sigmal_mat": "userdef",
            "sigmal": "oxide.def.sigmal",
            "editModelInputs": True,
            "minput_temperature_src": "userdef",
            "minput_temperature": "Tcell",
        },
    )
    for side, potential, eq, exchange in (
        ("x_min", "0[V]", "0[V]", I0_A),
        ("x_max", "Vcell", "Erev", I0_C),
    ):
        await model.end(
            "cd",
            side,
            "ElectrodeSurface",
            phisext0=potential,
            editModelInputs=True,
            minput_temperature_src="userdef",
            minput_temperature="Tcell",
            **{
                # The reaction has its own temperature input in COMSOL 6.4.
                "er1.editModelInputs": True,
                "er1.minput_temperature_src": "userdef",
                "er1.minput_temperature": "Tcell",
                "er1.Eeq": eq,
                "er1.ElectrodeKinetics": "ButlerVolmer",
                "er1.i0": f"{exchange}[A/m^2]",
                "er1.nm": "2",
                "er1.alphaa": "1",
                "er1.alphac": "1",
            },
        )
    for i, voltage in enumerate(VOLTAGES):
        if i:
            await model.tool("param_set", params={"Vcell": f"{voltage}[V]"})
            # param_set invalidates geometry and mesh, even for voltage changes.
            await model.tool("geom_build")
        elements = await model.mesh()
        await model.tool(
            "study_solve", study_type="Stationary", step_params={"usestol": "on", "stol": "1e-7"}
        )
        phi = await model.field(f"phi_{i}", "phil", "V")
        current = await model.field(f"current_{i}", "cd.Ilx", "A/m^2")
        checks = compare(phi, current, voltage) if model.live else {"status": "MOCK_ONLY"}
        yield {
            "case": i,
            "voltage_V": voltage,
            "elements": elements,
            "phi_nodes": len(phi),
            "current_nodes": len(current),
            **checks,
        }


if __name__ == "__main__":
    raise SystemExit(main("sofc_polarization", solve, __doc__))
