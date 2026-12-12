"""Pressure acoustics in a closed-end duct. Add --live for a three-frequency sweep."""

from __future__ import annotations

import numpy as np
from _stdio_case import Block, main

LENGTH, WIDTH, SPEED = 0.30, 0.04, 343.0  # m, m, m/s
FREQUENCIES = (100, 200, 400)
LIMIT = 0.005  # Pa, including CSV rounding


def compare(data: np.ndarray, frequency: int) -> dict:
    x, pressure = data[:, 0], data[:, 3]
    k = 2 * np.pi * frequency / SPEED
    reference = np.cos(k * (LENGTH - x)) / np.cos(k * LENGTH)
    error = float(np.max(np.abs(pressure - reference)))
    return {
        "status": "PASS" if error <= LIMIT else "FAIL",
        "end_pressure_Pa": float(pressure[x == x.max()].mean()),
        "end_ref_Pa": float(1 / np.cos(k * LENGTH)),
        "max_error_Pa": error,
        "limit_Pa": LIMIT,
    }


async def solve(model: Block):
    await model.build(LENGTH, WIDTH)
    await model.tool(
        "material_define",
        tag="air",
        label="Lossless air",
        properties={"density": "1.204[kg/m^3]", "soundspeed": f"{SPEED}[m/s]"},
    )
    await model.tool("physics_add", tag="acpr", interface="PressureAcoustics")
    await model.end("acpr", "x_min", "Pressure", p0="1[Pa]")
    elements = await model.mesh()
    # Mock supplies one synthetic frame only.
    frequencies = FREQUENCIES if model.live else FREQUENCIES[:1]
    await model.tool(
        "study_solve",
        study_type="FrequencyDomain",
        step_params={"plist": " ".join(map(str, frequencies))},
    )
    for index, freq in enumerate(frequencies, start=1):
        data = await model.field(f"pressure_{freq}Hz", "real(acpr.p_t)", "Pa", index)
        checks = compare(data, freq) if model.live else {"status": "MOCK_ONLY"}
        yield {
            "frequency_Hz": freq,
            "solution_index": index,
            "elements": elements,
            "nodes": len(data),
            **checks,
        }


if __name__ == "__main__":
    raise SystemExit(main("acoustic_duct", solve, __doc__))
