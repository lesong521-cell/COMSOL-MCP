"""COMSOL Java API tag registry, alias correction, and material presets."""

from __future__ import annotations

import json
from typing import Any

VERIFIED_PHYSICS: dict[str, dict[str, str]] = {
    "HeatTransfer": {
        "description": "Heat Transfer in Solids",
        "verified_in": "6.2, 6.4 (client-server required in 6.4)",
        "primary_field": "T",
    },
    "HeatTransferInFluids": {
        "description": "Heat Transfer in Fluids",
        "verified_in": "6.4",
        "primary_field": "T",
    },
    "SolidMechanics": {
        "description": "Solid Mechanics (structural statics/dynamics)",
        "verified_in": "6.2, 6.4",
        "primary_field": "solid.disp",
    },
    "Shell": {
        "description": "Shell (3D structural thin plates, solar glass, and frames)",
        "verified_in": "6.4",
        "primary_field": "shell.disp",
    },
    "LayeredShell": {
        "description": "Layered Shell (Composite Materials Module multi-layer laminate)",
        "verified_in": "6.4",
        "primary_field": "lshell.disp",
    },
    "Electrostatics": {
        "description": "Electrostatics (electric potential V)",
        "verified_in": "6.4",
        "primary_field": "V",
    },
    "LaminarFlow": {
        "description": "Laminar Single-Phase Fluid Flow",
        "verified_in": "6.4",
        "primary_field": "spf.U",
    },
    "ConductiveMedia": {
        "description": "Electric Currents (conductive media)",
        "verified_in": "6.4",
        "primary_field": "V",
    },
    "InductionCurrents": {
        "description": "Magnetic Fields / Induction Currents (AC/DC; replaces removed 'MagneticFields' tag in COMSOL 6.4)",
        "verified_in": "6.4",
        "primary_field": "mf.normB",
    },
    "MagnetostaticsNoCurrents": {
        "description": "Magnetic Fields, No Currents (AC/DC permanent magnets / scalar magnetic potential)",
        "verified_in": "6.4",
        "primary_field": "mfnc.normB",
    },
    "ElectromagneticWaves": {
        "description": "RF Module: Electromagnetic Waves, Frequency Domain (emw)",
        "verified_in": "6.4",
        "primary_field": "emw.normE",
    },
    "ElectromagneticWavesFrequencyDomain": {
        "description": "Wave Optics: Electromagnetic Waves, Frequency Domain",
        "verified_in": "6.4",
        "primary_field": "ewfd.normE",
    },
    "PressureAcoustics": {
        "description": "Pressure Acoustics, Frequency Domain",
        "verified_in": "6.2, 6.4",
        "primary_field": "acpr.p_t",
    },
    "ElasticWavesTimeExplicit": {
        "description": "Elastic Waves, Time Explicit (dG-FEM transient elastic/ultrasonic wave propagation)",
        "verified_in": "6.4",
        "primary_field": "elte.vel",
    },
    "PressureAcousticsTimeExplicit": {
        "description": "Pressure Acoustics, Time Explicit (dG-FEM transient acoustic wave propagation)",
        "verified_in": "6.4",
        "primary_field": "p",
    },
    "TransientPressureAcoustics": {
        "description": "Pressure Acoustics, Transient (FEM time-dependent; replaces 'PressureAcousticsTransient' in COMSOL 6.4)",
        "verified_in": "6.4",
        "primary_field": "p",
    },
    "ConvectedWaveEquation": {
        "description": "Convected Wave Equation, Time Explicit (flow-coupled ultrasonic wave propagation)",
        "verified_in": "6.4",
        "primary_field": "p",
    },
    "ElasticWaves": {
        "description": "Elastic Waves, Frequency Domain",
        "verified_in": "6.4",
        "primary_field": "elw.disp",
    },
    "WaterElectrolyzer": {
        "description": "Water Electrolyzer (PEMWE, Alkaline, AEMWE, SOEC)",
        "verified_in": "6.4",
        "primary_field": "we.phil",
    },
    "SecondaryCurrentDistribution": {
        "description": "Electrolyte conduction with electrode kinetics (Butler-Volmer / Tafel)",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "PrimaryCurrentDistribution": {
        "description": "Primary Current Distribution (ohmic electrolyte/electrode transport)",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "TertiaryCurrentDistributionNernstPlanck": {
        "description": "Tertiary Current Distribution, Nernst-Planck (species + migration)",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "DilutedSpecies": {
        "description": "Transport of Diluted Species (O2/species convection-diffusion-reaction)",
        "verified_in": "6.4",
        "primary_field": "c",
    },
    "ConcentratedSpecies": {
        "description": "Transport of Concentrated Species (Maxwell-Stefan multicomponent)",
        "verified_in": "6.4",
        "primary_field": "w1",
    },
    "FreeAndPorousMediaFlow": {
        "description": "Free and Porous Media Flow (Brinkman + Navier-Stokes)",
        "verified_in": "6.4",
        "primary_field": "fp.U",
    },
    "Brinkman": {
        "description": "Brinkman Equations (porous electrode/GDL flow)",
        "verified_in": "6.4",
        "primary_field": "br.U",
    },
    "DarcysLaw": {
        "description": "Darcy's Law (porous media pressure-driven flow)",
        "verified_in": "6.4",
        "primary_field": "p",
    },
    "HydrogenFuelCell": {
        "description": "Hydrogen Fuel Cell (PEMFC / SOFC gas-diffusion + electrochemistry)",
        "verified_in": "6.4",
        "primary_field": "hfc.phil",
    },
    "CoefficientFormPDE": {
        "description": "Coefficient Form PDE (general custom PDE)",
        "verified_in": "6.2, 6.3",
        "primary_field": "u",
    },
    "GeneralFormPDE": {
        "description": "General Form PDE (conservative flux form)",
        "verified_in": "6.2, 6.3",
        "primary_field": "u",
    },
    "WeakFormPDE": {
        "description": "Weak Form PDE (variational formulation)",
        "verified_in": "6.2, 6.3",
        "primary_field": "u",
    },
    "ElectrodepositionSecondary": {
        "description": "Electrodeposition, Secondary (uses DepositingElectrodeSurface, not ElectrodeSurface)",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "ElectrodepositionTertiaryNP": {
        "description": "Electrodeposition, Tertiary Nernst-Planck (uses DepositingElectrodeSurface)",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "PhaseField": {
        "description": "Phase Field (diffuse interface tracking for deposition/dendrite morphology)",
        "verified_in": "6.4",
        "primary_field": "pf.Vf1",
    },
    "LithiumIonBatteryMPH": {
        "description": "Lithium-Ion Battery (electrochemistry, porous electrode & Li plating)",
        "verified_in": "6.4",
        "primary_field": "phil",
    },
    "LumpedBattery": {
        "description": "Lumped Battery (reduced-order electrochemistry)",
        "verified_in": "6.3",
        "primary_field": "lb.V_cell",
    },
}

PHYSICS_ALIASES: dict[str, str] = {
    "heattransferinsolids": "HeatTransfer",
    "heattransfersolids": "HeatTransfer",
    "heat_transfer": "HeatTransfer",
    "ht": "HeatTransfer",
    "htf": "HeatTransferInFluids",
    "structuralmechanics": "SolidMechanics",
    "solid": "SolidMechanics",
    "solid_mechanics": "SolidMechanics",
    "shell": "Shell",
    "layered_shell": "LayeredShell",
    "layeredshell": "LayeredShell",
    "composite_shell": "LayeredShell",
    "electrostatic": "Electrostatics",
    "es": "Electrostatics",
    "fluidflow": "LaminarFlow",
    "cfd": "LaminarFlow",
    "spf": "LaminarFlow",
    "laminar": "LaminarFlow",
    "ec": "ConductiveMedia",
    "electriccurrents": "ConductiveMedia",
    "mf": "InductionCurrents",
    "magneticfields": "InductionCurrents",
    "magnetic_fields": "InductionCurrents",
    "acdc_mf": "InductionCurrents",
    "inductioncurrents": "InductionCurrents",
    "induction_currents": "InductionCurrents",
    "mfnc": "MagnetostaticsNoCurrents",
    "magneticfieldsnocurrents": "MagnetostaticsNoCurrents",
    "magnetostatics": "MagnetostaticsNoCurrents",
    "emw": "ElectromagneticWaves",
    "rf": "ElectromagneticWaves",
    "electromagnetic_waves": "ElectromagneticWaves",
    "electromagneticwaves": "ElectromagneticWaves",
    "ewfd": "ElectromagneticWavesFrequencyDomain",
    "wave_optics": "ElectromagneticWavesFrequencyDomain",
    "acoustics": "PressureAcoustics",
    "pressure_acoustics": "PressureAcoustics",
    "elte": "ElasticWavesTimeExplicit",
    "elastic_waves_time_explicit": "ElasticWavesTimeExplicit",
    "elasticwavestimeexplicit": "ElasticWavesTimeExplicit",
    "ultrasonic": "ElasticWavesTimeExplicit",
    "pate": "PressureAcousticsTimeExplicit",
    "pressure_acoustics_time_explicit": "PressureAcousticsTimeExplicit",
    "pressureacousticstimeexplicit": "PressureAcousticsTimeExplicit",
    "actd": "TransientPressureAcoustics",
    "pressureacousticstransient": "TransientPressureAcoustics",
    "pressure_acoustics_transient": "TransientPressureAcoustics",
    "transient_pressure_acoustics": "TransientPressureAcoustics",
    "pressureacousticstimedomain": "TransientPressureAcoustics",
    "cwe": "ConvectedWaveEquation",
    "convected_wave_equation": "ConvectedWaveEquation",
    "convectedwaveequation": "ConvectedWaveEquation",
    "elw": "ElasticWaves",
    "elastic_waves": "ElasticWaves",
    "elasticwaves": "ElasticWaves",
    "electrolyzer": "WaterElectrolyzer",
    "water_electrolyzer": "WaterElectrolyzer",
    "waterelectrolyzer": "WaterElectrolyzer",
    "pemwe": "WaterElectrolyzer",
    "pem_electrolyzer": "WaterElectrolyzer",
    "alkaline_electrolyzer": "WaterElectrolyzer",
    "aem_electrolyzer": "WaterElectrolyzer",
    "soec": "WaterElectrolyzer",
    "we": "WaterElectrolyzer",
    "scd": "SecondaryCurrentDistribution",
    "cd": "SecondaryCurrentDistribution",
    "secondary_current_distribution": "SecondaryCurrentDistribution",
    "secondarycurrentdistribution": "SecondaryCurrentDistribution",
    "electrochemistry": "SecondaryCurrentDistribution",
    "pcd": "PrimaryCurrentDistribution",
    "primary_current_distribution": "PrimaryCurrentDistribution",
    "primarycurrentdistribution": "PrimaryCurrentDistribution",
    "tcd": "TertiaryCurrentDistributionNernstPlanck",
    "tertiary_current_distribution": "TertiaryCurrentDistributionNernstPlanck",
    "nernst_planck": "TertiaryCurrentDistributionNernstPlanck",
    "tds": "DilutedSpecies",
    "diluted_species": "DilutedSpecies",
    "dilutedspecies": "DilutedSpecies",
    "transportofdilutedspecies": "DilutedSpecies",
    "tcs": "ConcentratedSpecies",
    "concentrated_species": "ConcentratedSpecies",
    "concentratedspecies": "ConcentratedSpecies",
    "transportofconcentratedspecies": "ConcentratedSpecies",
    "fp": "FreeAndPorousMediaFlow",
    "porous_flow": "FreeAndPorousMediaFlow",
    "free_porous_flow": "FreeAndPorousMediaFlow",
    "br": "Brinkman",
    "brinkman": "Brinkman",
    "brinkmanequations": "Brinkman",
    "darcylaw": "DarcysLaw",
    "darcys_law": "DarcysLaw",
    "dl": "DarcysLaw",
    "fuelcell": "HydrogenFuelCell",
    "fuel_cell": "HydrogenFuelCell",
    "hfc": "HydrogenFuelCell",
    "hydrogen_fuel_cell": "HydrogenFuelCell",
    "pde": "CoefficientFormPDE",
    "coefficient_form_pde": "CoefficientFormPDE",
    "general_form_pde": "GeneralFormPDE",
    "weak_form_pde": "WeakFormPDE",
    "edsec": "ElectrodepositionSecondary",
    "electrodeposition": "ElectrodepositionSecondary",
    "electrodeposition_secondary": "ElectrodepositionSecondary",
    "edtnp": "ElectrodepositionTertiaryNP",
    "electrodeposition_tertiary": "ElectrodepositionTertiaryNP",
    "pf": "PhaseField",
    "phase_field": "PhaseField",
    "phasefield": "PhaseField",
    "battery": "LithiumIonBatteryMPH",
    "liion": "LithiumIonBatteryMPH",
    "lithium_ion_battery": "LithiumIonBatteryMPH",
    "lumped_battery": "LumpedBattery",
}

VERIFIED_BOUNDARY_FEATURES: dict[str, dict[str, str]] = {
    "HeatTransfer": {
        "TemperatureBoundary": "Fixed boundary temperature (property: T0)",
        "BoundaryHeatSource": "Surface / laser heat flux (property: Qb)",
        "HeatFluxBoundary": "Surface heat flux or convective cooling boundary (HeatFluxType='ConvectiveHeatFlux', h, Text; or 'GeneralInwardHeatFlux', q0)",
        "HeatSource": "Volumetric heat source (dim=3, property: Q0)",
        "ThermalInsulation": "Default insulating boundary",
        "ConvectiveHeatFlux": "Alias routed to HeatFluxBoundary with HeatFluxType='ConvectiveHeatFlux' (note: direct ConvectiveHeatFlux tag throws Unknown feature ID in COMSOL 6.4)",
        "HeatFlux": "Convective/general boundary heat flux (check COMSOL 6.4 properties)",
    },
    "SolidMechanics": {
        "Fixed": "Zero displacement Dirichlet constraint (note: tag is Fixed in COMSOL 6.4)",
        "BoundaryLoad": "Surface load/traction (forceType='ForceArea'|'FollowerPressure', forceReferenceArea, pressure)",
        "SymmetrySolid": "Symmetry plane boundary (zero normal displacement; note: tag is SymmetrySolid, not Symmetry)",
        "Roller": "Zero normal displacement roller support boundary",
        "Displacement2": "Prescribed displacement on 3D boundary (dim=2; Direction=['0','0','1'], U0=['0','0','0'])",
        "Displacement1": "Prescribed displacement on edge (dim=1; Direction, U0)",
        "Displacement0": "Prescribed displacement on point (dim=0; Direction, U0)",
        "SpringFoundation2": "Elastic foundation on 3D boundary (dim=2; SpringType='kPerArea', kPerArea)",
        "SpringFoundation3": "Elastic foundation on domain (dim=3; SpringType='kPerVolume', kPerVolume)",
        "SpringFoundation1": "Elastic foundation on edge (dim=1; SpringType='kPerLine', kPerLine)",
        "ThinElasticLayer": "Thin elastic adhesive/silicone interface layer (dim=2; kPerArea, Es, ds)",
        "PiezoelectricMaterialModel": "Piezoelectric material domain constitutive model (for PiezoelectricEffect coupling)",
        "RigidConnector": "Rigid mounting clamp/pad connector boundary (dim=2)",
        "Gravity": "Volumetric gravity body load (dim=3; g=['0','0','-g_const'])",
        "BodyLoad": "Volumetric body force (dim=3; forceType='ForceVolume', forceReferenceVolume)",
        "EdgeLoad": "Line load on edge (dim=1; forceType='ForceLength', forceReferenceLength)",
        "PointLoad": "Concentrated point force (dim=0; forceType='ForcePerPoint', forcePoint)",
        "LowReflectingBoundary": "Absorbing wave boundary",
        "Free": "Default free boundary (auto-created, selection read-only)",
    },
    "Shell": {
        "Fixed": "Zero displacement and rotation constraint (dim=1 edge or dim=2 face)",
        "SimplySupported": "Simply supported shell edge (dim=1)",
        "FaceLoad": "Surface load/pressure on shell face (dim=2; forceType='ForceArea'|'FollowerPressure')",
        "Gravity": "Shell gravity self-weight (dim=2; g)",
        "Displacement1": "Prescribed displacement on shell edge (dim=1; Direction, U0)",
        "Displacement2": "Prescribed displacement on shell face (dim=2; Direction, U0)",
        "SpringFoundation2": "Elastic foundation on shell face (dim=2; kPerArea)",
        "Free": "Default free edge (auto-created, selection read-only)",
    },
    "Electrostatics": {
        "ElectricPotential": "Fixed voltage boundary (property: V0)",
        "Ground": "Zero-potential ground boundary",
        "SurfaceChargeDensity": "Prescribed surface charge density (property: rhoqs)",
        "SpaceChargeDensity": "Volumetric space charge density (dim=3, property: rhoq)",
        "DomainTerminal": "Equipotential conducting solid domain terminal (dim=2/3; TerminalName, TerminalType='Voltage'|'Charge', V0)",
        "Terminal": "Boundary electrode terminal for capacitance es.C11 & energy es.intWe (dim=1/2; TerminalName, TerminalType='Voltage'|'Charge', V0)",
        "ForceCalculation": "Maxwell stress tensor electrostatic force on solid domain (dim=2/3; ForceName -> es.Forcex_<name>/Forcey_<name>/Forcez_<name>)",
        "ChargeConservationSolid": "Solid dielectric charge conservation domain (dim=2/3; epsilonr_mat, epsilonr)",
        "ChargeConservationPiezo": "Piezoelectric charge conservation domain (dim=2/3; coordinateSystem)",
        "FreeSpace": "Default air/vacuum electrostatic domain (tag: fsp1)",
        "SymmetryPlane": "Zero normal electric displacement symmetry boundary",
        "GlobalEquations": "Global ODE/DAE state equation (dim=0; name, equation, initialValueU) for pull-in voltage tracking",
        "ZeroCharge": "Default zero-charge boundary",
    },
    "LaminarFlow": {
        "Inlet": "Fluid inlet velocity/pressure boundary",
        "InletBoundary": "Fluid inlet boundary (COMSOL 6.4 verified; property: U0in)",
        "Outlet": "Fluid outlet pressure/flow boundary",
        "OutletBoundary": "Fluid outlet boundary (COMSOL 6.4 verified; property: p0)",
        "Wall": "No-slip or slip wall boundary",
        "VolumeForce": "Volumetric body force (dim=3)",
    },
    "ElectromagneticWavesFrequencyDomain": {
        "Scattering": "Plane wave input (IncidentField=EField, E0i vector) or open exit",
        "PerfectMagneticConductor": "Magnetic symmetry plane",
    },
    "PressureAcoustics": {
        "SoundHard": "Rigid reflective wall boundary",
        "SoundSoft": "Zero-pressure acoustic soft boundary",
        "Pressure": "Prescribed acoustic pressure (property: p0)",
        "Impedance": "Acoustic boundary impedance (property: Zn)",
        "NormalVelocity": "Normal acoustic velocity (property: nvel)",
        "NormalAcceleration": "Normal acoustic acceleration (property: nacc)",
        "PlaneWaveRadiation": "Plane-wave non-reflecting radiation boundary",
        "SphericalWaveRadiation": "Spherical-wave radiation boundary",
    },
    "ElasticWavesTimeExplicit": {
        "ElasticWavesTimeExplicitModel": "Default linear elastic wave domain model (tag: eltem1; IsotropicOption='Enu'|'CpCs')",
        "Damping": "Sub-feature under eltem1 for Rayleigh/attenuation damping",
        "PiezoelectricMaterialModel": "Piezoelectric transducer domain (coordinateSystem, StressCharge/StrainCharge)",
        "MechanicalDamping": "Sub-feature under PiezoelectricMaterialModel for mechanical damping",
        "PrescribedVelocity": "Prescribed particle velocity boundary (property: v, length-3 vector)",
        "BoundaryLoad": "Surface traction/pressure boundary (forceType='FollowerPressure'|'ForceArea', length-3 forceReferenceArea)",
        "LowReflectingBoundary": "Absorbing wave boundary (DampingType='PSwaves')",
        "Fracture": "Zero-thickness interior crack/flaw boundary (StiffnessType='kPerArea', kPerArea 9-elem)",
        "Symmetry": "Symmetry plane boundary (note: tag is Symmetry, NOT SymmetrySolid in elte)",
        "Roller": "Zero normal velocity roller support boundary",
        "BodyLoad": "Volumetric body force domain",
        "Free": "Default free stress boundary (auto-created)",
    },
    "PressureAcousticsTimeExplicit": {
        "NormalVelocity": "Normal acoustic particle velocity boundary (property: nvel)",
        "Pressure": "Prescribed acoustic pressure boundary (property: p0)",
        "Impedance": "Acoustic impedance / absorbing boundary (property: Zn)",
        "SoundHard": "Default rigid reflective wall boundary (tag: shb1)",
        "SoundSoft": "Zero-pressure acoustic soft boundary",
        "Symmetry": "Acoustic symmetry boundary",
    },
    "TransientPressureAcoustics": {
        "SoundHard": "Rigid reflective wall boundary",
        "SoundSoft": "Zero-pressure acoustic soft boundary",
        "Pressure": "Prescribed acoustic pressure (property: p0)",
        "Impedance": "Acoustic boundary impedance (property: Zn)",
        "NormalVelocity": "Normal acoustic velocity (property: nvel)",
        "NormalAcceleration": "Normal acoustic acceleration (property: nacc)",
        "PlaneWaveRadiation": "Plane-wave non-reflecting radiation boundary",
        "SphericalWaveRadiation": "Spherical-wave radiation boundary",
    },
    "WaterElectrolyzer": {
        "ElectrolytePhase": "Default electrolyte phase domain (tag: icph1; sigmal_mat, sigmal)",
        "ElectronicConductingPhase": "Default electronic conducting phase (tag: ecph1)",
        "H2GasPhase": "Default H2 gas phase (tag: h2gasph1)",
        "O2GasPhase": "Default O2 gas phase (tag: o2gasph1)",
        "Membrane": "Polymer electrolyte membrane domain (PEM/AEM)",
        "Separator": "Porous diaphragm/separator domain (Alkaline; property: epsl)",
        "H2GasDiffusionLayer": "H2 porous GDL/PTL domain (properties: sigmas_mat, sigmas)",
        "O2GasDiffusionLayer": "O2 porous GDL/PTL domain (properties: sigmas_mat, sigmas)",
        "H2GasElectrolyteCompartment": "Alkaline H2 compartment domain",
        "O2GasElectrolyteCompartment": "Alkaline O2 compartment domain",
        "H2GasDiffusionElectrode": "Porous H2 GDE domain",
        "O2GasDiffusionElectrode": "Porous O2 GDE domain",
        "ThinH2GasDiffusionElectrode": "Thin H2 catalyst layer boundary (auto-creates th2gder1)",
        "ThinO2GasDiffusionElectrode": "Thin O2 catalyst layer boundary (auto-creates to2gder1)",
        "ThinH2GasDiffusionElectrodeReaction": "Sub-feature of ThinH2GasDiffusionElectrode (i0_ref)",
        "ThinO2GasDiffusionElectrodeReaction": "Sub-feature of ThinO2GasDiffusionElectrode (i0_ref)",
        "H2ElectrodeSurface": "H2 cathode boundary (phisext0; auto-creates h2er1)",
        "O2ElectrodeSurface": "O2 anode boundary (phisext0; auto-creates o2er1)",
        "H2ElectrodeReaction": "Sub-feature of H2ElectrodeSurface (i0_ref, Eeq_ref)",
        "O2ElectrodeReaction": "Sub-feature of O2ElectrodeSurface (i0_ref, Eeq_ref)",
        "ElectricGround": "Sub-feature under ecph1 for electronic ground (0 V)",
        "ElectricPotential": "Sub-feature under ecph1 for applied cell potential (property: phisbnd)",
        "ElectrodeCurrent": "Sub-feature under ecph1 for applied current",
        "H2Inlet": "H2 gas inlet boundary",
        "H2Outlet": "H2 gas outlet boundary",
        "O2Inlet": "O2 gas inlet boundary",
        "O2Outlet": "O2 gas outlet boundary",
        "H2FlowChannel": "H2 gas flow channel domain",
        "O2FlowChannel": "O2 gas flow channel domain",
    },
    "SecondaryCurrentDistribution": {
        "Electrolyte": "Ionic conductivity (sigmal_mat=userdef and sigmal)",
        "ElectrodeSurface": "External electrode potential phisext0, er1.* reaction, and optional dissolving-depositing Species/Ms/rhos (String[])",
        "ElectrodeReaction": "Sub-feature of ElectrodeSurface (Eeq, ElectrodeKinetics, i0, alphaa, alphac, nm, Vib, Species)",
        "PorousElectrode": "Porous electrode domain",
        "PorousElectrodeReaction": "Sub-feature of PorousElectrode",
        "ElectrolytePotential": "Fixed electrolyte potential boundary (property: philbnd)",
        "ElectrolyteCurrent": "Applied average/total electrolyte current boundary (IonicCurrentType, Ial, Itl)",
        "ElectrolyteCurrentDensity": "Normal electrolyte current density boundary",
        "ElectricGround": "Electronic phase ground boundary",
        "ElectricPotential": "Electronic phase potential boundary",
        "ElectrodeCurrent": "Applied total electrode current",
        "Separator": "Porous separator domain",
        "Insulation": "Default insulating boundary",
    },
    "TertiaryCurrentDistributionNernstPlanck": {
        "SpeciesProperties": "Ion species charge/activity properties (tag: sp1)",
        "Electrolyte": "Nernst-Planck electrolyte domain (diffusivities, mobility model, initial concentrations)",
        "ElectrodeSurface": "Electrode boundary with optional dissolving-depositing Species/Ms/rhos (String[])",
        "ElectrodeReaction": "Sub-feature of ElectrodeSurface (nm, Vib, Species, ElectrodeKinetics, i0_ref, alphaa, alphac)",
        "PorousElectrode": "Porous electrode domain",
        "PorousElectrodeReaction": "Sub-feature of PorousElectrode",
        "HighlyConductivePorousElectrode": "Highly conductive porous electrode domain",
        "ElectrolytePotential": "Fixed electrolyte potential boundary (property: philbnd)",
        "ElectrolyteCurrent": "Applied average/total electrolyte current boundary (IonicCurrentType, Ial, Itl)",
        "Concentration": "Fixed ion concentration boundary (c0)",
        "Inflow": "Convective/concentration inflow boundary",
        "Outflow": "Convective outflow boundary",
        "NoFlux": "Default zero-flux boundary",
        "ElectricInsulation": "Default electric insulation boundary",
        "Insulation": "Default insulating boundary",
    },
    "ElectrodepositionSecondary": {
        "Electrolyte": "Ionic conductivity (sigmal_mat=userdef and sigmal)",
        "FreeDeformation": "Default free deformation domain (tag: free1)",
        "NonDepositingBoundary": "Default non-depositing boundary (tag: ndepb1)",
        "DepositingElectrodeSurface": "Depositing electrode boundary (use instead of ElectrodeSurface in COMSOL 6.4)",
        "DepositingElectrodeReaction": "Sub-feature of DepositingElectrodeSurface",
        "ElectrolyteCurrent": "Applied average/total electrolyte current boundary (IonicCurrentType, Ial, Itl)",
        "ElectrolytePotential": "Fixed electrolyte potential boundary (property: philbnd)",
        "Insulation": "Default insulating boundary",
    },
    "ElectrodepositionTertiaryNP": {
        "Electrolyte": "Nernst-Planck electrolyte domain",
        "FreeDeformation": "Default free deformation domain (tag: free1)",
        "NonDepositingBoundary": "Default non-depositing boundary (tag: ndepb1)",
        "DepositingElectrodeSurface": "Depositing electrode boundary (use instead of ElectrodeSurface in COMSOL 6.4)",
        "DepositingElectrodeReaction": "Sub-feature of DepositingElectrodeSurface",
        "ElectrolyteCurrent": "Applied average/total electrolyte current boundary (IonicCurrentType, Ial, Itl)",
        "ElectrolytePotential": "Fixed electrolyte potential boundary (property: philbnd)",
        "Insulation": "Default insulating boundary",
    },
    "LithiumIonBatteryMPH": {
        "SOCAndInitialChargeDistribution": "Initial SOC and charge balance node (default tag: socicd1)",
        "Separator": "Porous separator domain",
        "PorousElectrode": "Porous electrode domain",
        "ParticleIntercalation": "Sub-feature of PorousElectrode for solid-state Li diffusion",
        "PorousElectrodeReaction": "Sub-feature of PorousElectrode for intercalation/plating kinetics",
        "ElectrodeSurface": "Lithium metal electrode boundary (Species='Li', Ms, rhos)",
        "ElectrodeReaction": "Sub-feature of ElectrodeSurface (ElectrodeKinetics='LithiumMetal'|'ButlerVolmer')",
        "ElectricGround": "Electronic phase ground boundary",
        "LoadCycle": "Charge/discharge/pulse load cycle node",
        "ChargeDischargeCycling": "Automated cycling boundary feature",
        "Insulation": "Default insulating boundary",
        "NoFlux": "Default zero-flux boundary",
    },
    "PhaseField": {
        "PhaseFieldModel": "Diffuse-interface phase field model parameters (default tag: pfm1)",
        "WettedWall": "Wetted wall contact angle boundary",
        "InletBoundary": "Phase inlet boundary",
        "OutletBoundary": "Phase outlet boundary",
    },
    "PrimaryCurrentDistribution": {
        "Electrolyte": "Default electrolyte domain (tag: ice1; sigmal_mat, sigmal)",
        "ElectrodeSurface": "Electrode boundary (phisext0)",
        "ElectrodeReaction": "Sub-feature of ElectrodeSurface (Eeq)",
        "PorousElectrode": "Porous electrode domain",
        "PorousElectrodeReaction": "Sub-feature of PorousElectrode",
        "ElectrolytePotential": "Fixed electrolyte potential boundary (property: philbnd)",
        "ElectrolyteCurrentDensity": "Normal electrolyte current density boundary",
        "ElectricGround": "Electronic phase ground boundary",
        "ElectricPotential": "Electronic phase potential boundary",
        "ElectrodeCurrent": "Applied total electrode current",
        "Separator": "Porous separator domain",
        "Insulation": "Default insulating boundary",
    },
    "FreeAndPorousMediaFlow": {
        "FluidProperties": "Free-flow fluid domain properties",
        "PorousMedium": "Porous medium domain (Brinkman)",
        "InletBoundary": "Fluid inlet boundary (property: U0in)",
        "OutletBoundary": "Fluid outlet boundary (property: p0)",
        "WallBC": "Wall boundary condition",
        "Gravity": "Volumetric gravity force",
    },
    "DilutedSpecies": {
        "Fluid": "Default species transport domain properties (tag: cdm1; D_c_mat, D_c)",
        "SpeciesProperties": "Default species definition node (tag: sp1)",
        "Concentration": "Fixed species concentration boundary (species=['1'], c0=['c_air'])",
        "FluxBoundary": "Prescribed inward molar flux boundary (species=['1'], J0=['...'])",
        "Inflow": "Convective/concentration inflow boundary (c0)",
        "Outflow": "Convective outflow boundary",
        "NoFlux": "Default zero-flux boundary (tag: nflx1)",
        "PorousMedium": "Porous medium species transport domain",
        "Reactions": "Volumetric reaction source domain (R_c)",
    },
    "CoefficientFormPDE": {
        "DirichletBoundary": "Prescribed field value u=r (property: r)",
        "FluxBoundary": "Neumann/Robin flux boundary (properties: g, q)",
        "ZeroFluxBoundary": "Homogeneous Neumann boundary",
        "WeakContribution": "Weak-form boundary contribution (property: weak)",
        "PeriodicCondition": "Periodic boundary condition",
    },
    "ConductiveMedia": {
        "ElectricPotential": "Fixed electric potential (property: V0)",
        "Ground": "Zero-potential ground boundary",
        "NormalCurrentDensity": "Normal current density (property: Jn)",
        "ElectricInsulation": "Insulating boundary",
    },
    "InductionCurrents": {
        "FreeSpace": "Default air/vacuum magnetic domain (tag: fsp1; ignores solid sigma/mur)",
        "AmperesLawSolid": "Solid conducting/magnetic domain constitutive law (sigma_mat/sigma, mur_mat/mur)",
        "Coil": "Single or homogenized multiturn coil domain (ConductorModel, CoilExcitation, ICoil)",
        "ExternalCurrentDensity": "Volumetric external current density (property: Je)",
        "ForceCalculation": "Maxwell stress / Lorentz force on domain (ForceName -> mf.Forcex_<name>/Forcey_<name>)",
        "MagneticInsulation": "Default tangential magnetic insulation",
        "MagneticField": "Prescribed tangential magnetic field (property: H0)",
        "AxialSymmetry": "Default 2D axisymmetric symmetry axis (r=0)",
        "ImpedanceBoundaryCondition": "Surface impedance boundary for thin skin-depth conductors",
    },
    "MagnetostaticsNoCurrents": {
        "FreeSpace": "Default air/vacuum domain (tag: fsp1)",
        "MagneticFluxConservationSolid": "Solid magnetic material constitutive law (mur_mat/mur)",
        "Magnet": "Permanent magnet domain (remanent flux density, north/south sub-features)",
        "SymmetryPlane": "Magnetic symmetry/antisymmetry plane",
        "ForceCalculation": "Maxwell stress force on solid domain (ForceName)",
        "MagneticInsulation": "Default magnetic insulation boundary",
    },
    "ElectromagneticWaves": {
        "WaveEquationElectric": "Default RF frequency-domain wave equation domain (tag: wee1)",
        "PerfectElectricConductor": "Default PEC metal wall boundary",
        "PerfectMagneticConductor": "Magnetic symmetry boundary",
        "Impedance": "Lossy metal wall impedance boundary (surfaceImpedanceDefinition, definedBy='conductivity', sigmaScalar)",
        "Scattering": "Scattering / absorbing open boundary",
        "Port": "Waveguide port boundary",
        "LumpedPort": "Lumped RF excitation port boundary",
    },
}

BOUNDARY_ALIASES: dict[str, dict[str, str]] = {
    "HeatTransfer": {
        "temperature": "TemperatureBoundary",
        "inwardheatflux": "BoundaryHeatSource",
        "boundaryheatflux": "BoundaryHeatSource",
        "heatfluxboundary": "HeatFluxBoundary",
        "convection": "HeatFluxBoundary",
        "convectiveheatflux": "HeatFluxBoundary",
    },
    "SolidMechanics": {
        "fixedconstraint": "Fixed",
        "fixed_constraint": "Fixed",
        "clamp": "Fixed",
        "load": "BoundaryLoad",
        "pressure": "BoundaryLoad",
        "symmetry": "SymmetrySolid",
        "symmetryplane": "SymmetrySolid",
        "prescribeddisplacement": "Displacement2",
        "prescribed_displacement": "Displacement2",
        "springfoundation": "SpringFoundation2",
        "spring_foundation": "SpringFoundation2",
        "elasticfoundation": "SpringFoundation2",
        "elastic_foundation": "SpringFoundation2",
        "absorbingboundary": "LowReflectingBoundary",
    },
    "Shell": {
        "fixedconstraint": "Fixed",
        "fixed_constraint": "Fixed",
        "boundaryload": "FaceLoad",
        "load": "FaceLoad",
        "pressure": "FaceLoad",
        "simply_supported": "SimplySupported",
        "prescribeddisplacement": "Displacement1",
        "prescribed_displacement": "Displacement1",
        "springfoundation": "SpringFoundation2",
        "spring_foundation": "SpringFoundation2",
    },
    "Electrostatics": {
        "voltage": "ElectricPotential",
        "potential": "ElectricPotential",
        "gnd": "Ground",
        "domainterminal": "DomainTerminal",
        "domain_terminal": "DomainTerminal",
        "boundaryterminal": "Terminal",
        "boundary_terminal": "Terminal",
        "terminal": "Terminal",
        "force": "ForceCalculation",
        "forcecalculation": "ForceCalculation",
        "force_calculation": "ForceCalculation",
        "maxwellforce": "ForceCalculation",
        "electrostaticforce": "ForceCalculation",
        "dielectric": "ChargeConservationSolid",
        "chargeconservation": "ChargeConservationSolid",
        "charge_conservation": "ChargeConservationSolid",
        "globalequation": "GlobalEquations",
        "global_equations": "GlobalEquations",
        "ode": "GlobalEquations",
        "symmetry": "SymmetryPlane",
        "symmetryplane": "SymmetryPlane",
    },
    "ConductiveMedia": {
        "voltage": "ElectricPotential",
        "potential": "ElectricPotential",
        "gnd": "Ground",
    },
    "ElectromagneticWavesFrequencyDomain": {
        "scatteringboundarycondition": "Scattering",
        "pmc": "PerfectMagneticConductor",
    },
    "PressureAcoustics": {
        "hardwall": "SoundHard",
        "softwall": "SoundSoft",
        "radiation": "PlaneWaveRadiation",
    },
    "ElasticWavesTimeExplicit": {
        "velocity": "PrescribedVelocity",
        "prescribed_velocity": "PrescribedVelocity",
        "symmetrysolid": "Symmetry",
        "symmetry_solid": "Symmetry",
        "crack": "Fracture",
        "flaw": "Fracture",
        "absorbingboundary": "LowReflectingBoundary",
        "absorbing_boundary": "LowReflectingBoundary",
        "piezoelectric": "PiezoelectricMaterialModel",
        "piezo": "PiezoelectricMaterialModel",
        "load": "BoundaryLoad",
        "pressure": "BoundaryLoad",
    },
    "PressureAcousticsTimeExplicit": {
        "hardwall": "SoundHard",
        "softwall": "SoundSoft",
        "velocity": "NormalVelocity",
    },
    "TransientPressureAcoustics": {
        "hardwall": "SoundHard",
        "softwall": "SoundSoft",
        "radiation": "PlaneWaveRadiation",
    },
    "WaterElectrolyzer": {
        "cathode": "H2ElectrodeSurface",
        "her": "H2ElectrodeSurface",
        "anode": "O2ElectrodeSurface",
        "oer": "O2ElectrodeSurface",
        "ground": "ElectricGround",
        "gnd": "ElectricGround",
        "potential": "ElectricPotential",
        "voltage": "ElectricPotential",
    },
    "SecondaryCurrentDistribution": {
        "electrode": "ElectrodeSurface",
        "reaction": "ElectrodeReaction",
        "butler_volmer": "ElectrodeReaction",
        "ground": "ElectricGround",
        "gnd": "ElectricGround",
        "potential": "ElectricPotential",
        "electrolytecurrent": "ElectrolyteCurrent",
        "electrolyte_current": "ElectrolyteCurrent",
    },
    "TertiaryCurrentDistributionNernstPlanck": {
        "electrode": "ElectrodeSurface",
        "reaction": "ElectrodeReaction",
        "butler_volmer": "ElectrodeReaction",
        "electrolytecurrent": "ElectrolyteCurrent",
        "electrolyte_current": "ElectrolyteCurrent",
        "conc": "Concentration",
    },
    "ElectrodepositionSecondary": {
        "electrodesurface": "DepositingElectrodeSurface",
        "electrode_surface": "DepositingElectrodeSurface",
        "depositing_electrode": "DepositingElectrodeSurface",
        "electrolytecurrent": "ElectrolyteCurrent",
        "electrolyte_current": "ElectrolyteCurrent",
    },
    "ElectrodepositionTertiaryNP": {
        "electrodesurface": "DepositingElectrodeSurface",
        "electrode_surface": "DepositingElectrodeSurface",
        "depositing_electrode": "DepositingElectrodeSurface",
        "electrolytecurrent": "ElectrolyteCurrent",
        "electrolyte_current": "ElectrolyteCurrent",
    },
    "InductionCurrents": {
        "ampereslaw": "AmperesLawSolid",
        "amperes_law": "AmperesLawSolid",
        "solid": "AmperesLawSolid",
        "coil": "Coil",
        "winding": "Coil",
        "force": "ForceCalculation",
        "forcecalculation": "ForceCalculation",
        "force_calculation": "ForceCalculation",
        "lorentzforce": "ForceCalculation",
        "maxwellforce": "ForceCalculation",
        "currentdensity": "ExternalCurrentDensity",
        "external_current_density": "ExternalCurrentDensity",
    },
    "ElectromagneticWaves": {
        "pec": "PerfectElectricConductor",
        "pmc": "PerfectMagneticConductor",
        "impedanceboundary": "Impedance",
        "impedance_boundary": "Impedance",
    },
    "PrimaryCurrentDistribution": {
        "electrode": "ElectrodeSurface",
        "reaction": "ElectrodeReaction",
        "ground": "ElectricGround",
        "gnd": "ElectricGround",
        "potential": "ElectricPotential",
    },
    "DilutedSpecies": {
        "flux": "FluxBoundary",
        "speciesflux": "FluxBoundary",
        "molarflux": "FluxBoundary",
        "transportproperties": "Fluid",
        "o2_inlet": "Concentration",
        "o2_consumption": "FluxBoundary",
    },
}

VERIFIED_MULTIPHYSICS: dict[str, str] = {
    "ThermalExpansion": "Thermal expansion routed via SolidMechanics lemm1 sub-feature",
    "JouleHeating": "Couples ConductiveMedia electric currents and HeatTransfer (ElectromagneticHeating)",
    "ElectrochemicalHeating": "Couples electrochemistry/electrolyzer heat sources to HeatTransfer",
    "NonIsothermalFlow": "Couples HeatTransferInFluids/HeatTransfer and LaminarFlow",
    "ReactingFlowH2GasPhase": "Couples WaterElectrolyzer H2 gas phase to porous/free flow",
    "ReactingFlowO2GasPhase": "Couples WaterElectrolyzer O2 gas phase to porous/free flow",
    "ElectromagneticHeating": "Couples InductionCurrents/ConductiveMedia heating to HeatTransfer (alias: InductionHeating)",
    "InductionHeating": "Alias of ElectromagneticHeating binding InductionCurrents + HeatTransfer",
    "AcousticStructureBoundary": "Couples PressureAcoustics/TransientPressureAcoustics and SolidMechanics",
    "AcousticStructureBoundaryTimeExplicit": "Couples PressureAcousticsTimeExplicit and ElasticWavesTimeExplicit (requires .selection().all() in COMSOL 6.4)",
    "PairAcousticStructureBoundaryTimeExplicit": "Pair coupling between PressureAcousticsTimeExplicit and ElasticWavesTimeExplicit on assembly meshes",
    "PiezoelectricEffect": "Couples SolidMechanics (PiezoelectricMaterialModel) and Electrostatics (ChargeConservationPiezo)",
    "PiezoelectricEffectTimeExplicit": "Couples ElasticWavesTimeExplicit (PiezoelectricMaterialModel) and Electrostatics (ChargeConservationPiezo)",
    "AbsorbingLayer": "Coordinate system absorbing layer for time-explicit wave truncation (comp.coordSystem)",
    "PML": "Perfectly matched layer coordinate system for frequency-domain wave truncation (comp.coordSystem)",
    "VectorBase": "Orthonormal base vector coordinate system (comp.coordSystem; required with outofplane='1' for 2D PZT poling)",
    "ElectromechanicalForces": "Couples Electrostatics Maxwell stress tensor to SolidMechanics ('Electromechanics, Solid'; requires Solid_physics, Electrostatics_physics and DeformingDomain moving mesh)",
    "DeformingDomain": "Moving Mesh deforming air/dielectric domain (comp.common() with defineAllFrames(True); smoothingType='hyperelastic')",
    "MovingMeshSymmetry": "Moving Mesh Symmetry/Roller boundary (comp.common() type 'Symmetry')",
    "MovingMeshFixed": "Moving Mesh FixedBoundary constraint (comp.common() type 'FixedBoundary')",
    "DeformingDomainDeformedGeometry": "Deformed Geometry domain for plating/dissolution (comp.common() with defineAllFrames(True))",
    "PrescribedNormalMeshVelocity": "Deformed Geometry prescribed normal mesh velocity (comp.common() PrescribedNormalMeshVelocityDeformedGeometry)",
    "PrescribedNormalMeshDisplacement": "Deformed Geometry prescribed normal mesh displacement (comp.common() PrescribedNormalMeshDisplacementDeformedGeometry)",
    "DeformingElectrodeSurface": "Couples electrochemistry depositing boundary to Deformed Geometry (DeformingElectrodeSurfaceDeformedGeometry)",
    "NonDeformingBoundary": "Constrains non-depositing boundaries in Deformed Geometry (NonDeformingBoundaryDeformedGeometry)",
    "ComponentCoupling": "Component nonlocal operator (comp.cpl(): Average, Integration, Maximum, Minimum)",
}

STUDY_TYPES: dict[str, str] = {
    "Stationary": "Steady-state solver step",
    "Transient": "Time-dependent solver step (set tlist, rtol)",
    "Eigenfrequency": "Modal / eigenfrequency analysis",
    "FrequencyDomain": "Harmonic frequency-domain sweep",
    "FrequencyStationary": "Frequency-domain electromagnetics coupled to stationary heat transfer",
    "FrequencyTransient": "Frequency-domain electromagnetics coupled to transient heat transfer",
    "ModeAnalysis": "Waveguide / Lamb-wave cross-section mode analysis (SAFE; extracts solid.kn)",
    "CurrentDistributionInitialization": "Primary/secondary initialization step before Stationary/Transient",
}

MATERIAL_PRESETS: dict[str, dict[str, str | list[str]]] = {
    "aluminum": {
        "density": "2700 [kg/m^3]",
        "youngsmodulus": "70e9 [Pa]",
        "poissonsratio": "0.33",
        "thermalconductivity": "238 [W/(m*K)]",
        "heatcapacity": "900 [J/(kg*K)]",
        "thermalexpansioncoefficient": "23e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "copper": {
        "density": "8960 [kg/m^3]",
        "youngsmodulus": "110e9 [Pa]",
        "poissonsratio": "0.35",
        "thermalconductivity": "400 [W/(m*K)]",
        "heatcapacity": "385 [J/(kg*K)]",
        "thermalexpansioncoefficient": "17e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "steel": {
        "density": "7850 [kg/m^3]",
        "youngsmodulus": "200e9 [Pa]",
        "poissonsratio": "0.30",
        "thermalconductivity": "44.5 [W/(m*K)]",
        "heatcapacity": "475 [J/(kg*K)]",
        "thermalexpansioncoefficient": "12.3e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "silicon": {
        "density": "2329 [kg/m^3]",
        "youngsmodulus": "170e9 [Pa]",
        "poissonsratio": "0.28",
        "thermalconductivity": "130 [W/(m*K)]",
        "heatcapacity": "700 [J/(kg*K)]",
        "thermalexpansioncoefficient": "2.6e-6 [1/K]",
        "relativepermittivity": "11.7",
    },
    "water": {
        "density": "998 [kg/m^3]",
        "soundspeed": "1480 [m/s]",
        "thermalconductivity": "0.6 [W/(m*K)]",
        "heatcapacity": "4182 [J/(kg*K)]",
        "dynamicviscosity": "1.002e-3 [Pa*s]",
        "relativepermittivity": "80.1",
    },
    "air": {
        "density": "1.204 [kg/m^3]",
        "soundspeed": "343 [m/s]",
        "thermalconductivity": "0.0257 [W/(m*K)]",
        "heatcapacity": "1005 [J/(kg*K)]",
        "dynamicviscosity": "1.82e-5 [Pa*s]",
        "relativepermittivity": "1.0006",
    },
    "titanium": {
        "density": "4506 [kg/m^3]",
        "youngsmodulus": "116e9 [Pa]",
        "poissonsratio": "0.32",
        "thermalconductivity": "21.9 [W/(m*K)]",
        "heatcapacity": "522 [J/(kg*K)]",
        "thermalexpansioncoefficient": "8.6e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "gold": {
        "density": "19300 [kg/m^3]",
        "youngsmodulus": "79e9 [Pa]",
        "poissonsratio": "0.44",
        "thermalconductivity": "317 [W/(m*K)]",
        "heatcapacity": "129 [J/(kg*K)]",
        "thermalexpansioncoefficient": "14.2e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "silver": {
        "density": "10490 [kg/m^3]",
        "youngsmodulus": "83e9 [Pa]",
        "poissonsratio": "0.37",
        "thermalconductivity": "429 [W/(m*K)]",
        "heatcapacity": "235 [J/(kg*K)]",
        "thermalexpansioncoefficient": "18.9e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "glass": {
        "density": "2203 [kg/m^3]",
        "youngsmodulus": "73.1e9 [Pa]",
        "poissonsratio": "0.17",
        "thermalconductivity": "1.38 [W/(m*K)]",
        "heatcapacity": "703 [J/(kg*K)]",
        "thermalexpansioncoefficient": "0.55e-6 [1/K]",
        "relativepermittivity": "3.8",
    },
    "fr4": {
        "density": "1900 [kg/m^3]",
        "youngsmodulus": "22e9 [Pa]",
        "poissonsratio": "0.14",
        "thermalconductivity": "0.3 [W/(m*K)]",
        "heatcapacity": "1369 [J/(kg*K)]",
        "thermalexpansioncoefficient": "18e-6 [1/K]",
        "relativepermittivity": "4.5",
    },
    "pdms": {
        "density": "970 [kg/m^3]",
        "youngsmodulus": "750e3 [Pa]",
        "poissonsratio": "0.49",
        "thermalconductivity": "0.16 [W/(m*K)]",
        "heatcapacity": "1460 [J/(kg*K)]",
        "thermalexpansioncoefficient": "310e-6 [1/K]",
        "relativepermittivity": "2.75",
    },
    "nafion_117": {
        "density": "1980 [kg/m^3]",
        "thermalconductivity": "0.25 [W/(m*K)]",
        "heatcapacity": "1050 [J/(kg*K)]",
        "sigmal": "10 [S/m]",
        "relativepermittivity": "20",
    },
    "koh_30wt": {
        "density": "1280 [kg/m^3]",
        "thermalconductivity": "0.60 [W/(m*K)]",
        "heatcapacity": "3100 [J/(kg*K)]",
        "dynamicviscosity": "1.1e-3 [Pa*s]",
        "sigmal": "60 [S/m]",
        "relativepermittivity": "65",
    },
    "nickel": {
        "density": "8908 [kg/m^3]",
        "youngsmodulus": "200e9 [Pa]",
        "poissonsratio": "0.31",
        "thermalconductivity": "90.9 [W/(m*K)]",
        "heatcapacity": "444 [J/(kg*K)]",
        "thermalexpansioncoefficient": "13.4e-6 [1/K]",
        "electricconductivity": "1.43e7 [S/m]",
        "relativepermittivity": "1",
    },
    "graphite": {
        "density": "1800 [kg/m^3]",
        "youngsmodulus": "11e9 [Pa]",
        "poissonsratio": "0.20",
        "thermalconductivity": "20 [W/(m*K)]",
        "heatcapacity": "710 [J/(kg*K)]",
        "thermalexpansioncoefficient": "4.0e-6 [1/K]",
        "electricconductivity": "1e4 [S/m]",
        "relativepermittivity": "1",
    },
    "platinum": {
        "density": "21450 [kg/m^3]",
        "youngsmodulus": "168e9 [Pa]",
        "poissonsratio": "0.38",
        "thermalconductivity": "71.6 [W/(m*K)]",
        "heatcapacity": "133 [J/(kg*K)]",
        "thermalexpansioncoefficient": "8.8e-6 [1/K]",
        "electricconductivity": "9.43e6 [S/m]",
        "relativepermittivity": "1",
    },
    "carbon_gdl": {
        "density": "450 [kg/m^3]",
        "thermalconductivity": "1.7 [W/(m*K)]",
        "heatcapacity": "710 [J/(kg*K)]",
        "electricconductivity": "300 [S/m]",
        "relativepermittivity": "1",
    },
    "solar_glass": {
        "density": "2500 [kg/m^3]",
        "youngsmodulus": "72e9 [Pa]",
        "poissonsratio": "0.22",
        "thermalconductivity": "1.0 [W/(m*K)]",
        "heatcapacity": "750 [J/(kg*K)]",
        "thermalexpansioncoefficient": "8.5e-6 [1/K]",
        "relativepermittivity": "7.0",
    },
    "eva": {
        "density": "960 [kg/m^3]",
        "youngsmodulus": "11e6 [Pa]",
        "poissonsratio": "0.45",
        "thermalconductivity": "0.35 [W/(m*K)]",
        "heatcapacity": "2090 [J/(kg*K)]",
        "thermalexpansioncoefficient": "270e-6 [1/K]",
        "relativepermittivity": "3.1",
    },
    "poe": {
        "density": "880 [kg/m^3]",
        "youngsmodulus": "15e6 [Pa]",
        "poissonsratio": "0.45",
        "thermalconductivity": "0.30 [W/(m*K)]",
        "heatcapacity": "2100 [J/(kg*K)]",
        "thermalexpansioncoefficient": "200e-6 [1/K]",
        "relativepermittivity": "2.3",
    },
    "tedlar_backsheet": {
        "density": "1400 [kg/m^3]",
        "youngsmodulus": "3.5e9 [Pa]",
        "poissonsratio": "0.38",
        "thermalconductivity": "0.20 [W/(m*K)]",
        "heatcapacity": "1250 [J/(kg*K)]",
        "thermalexpansioncoefficient": "50e-6 [1/K]",
        "relativepermittivity": "3.5",
    },
    "aluminum_6063": {
        "density": "2700 [kg/m^3]",
        "youngsmodulus": "68.9e9 [Pa]",
        "poissonsratio": "0.33",
        "thermalconductivity": "200 [W/(m*K)]",
        "heatcapacity": "900 [J/(kg*K)]",
        "thermalexpansioncoefficient": "23.4e-6 [1/K]",
        "relativepermittivity": "1",
    },
    "silicone_adhesive": {
        "density": "1040 [kg/m^3]",
        "youngsmodulus": "2.0e6 [Pa]",
        "poissonsratio": "0.48",
        "thermalconductivity": "0.20 [W/(m*K)]",
        "heatcapacity": "1400 [J/(kg*K)]",
        "thermalexpansioncoefficient": "300e-6 [1/K]",
        "relativepermittivity": "3.0",
    },
    "polysilicon": {
        "density": "2320 [kg/m^3]",
        "youngsmodulus": "160e9 [Pa]",
        "poissonsratio": "0.22",
        "thermalconductivity": "34 [W/(m*K)]",
        "heatcapacity": "678 [J/(kg*K)]",
        "thermalexpansioncoefficient": "2.6e-6 [1/K]",
        "relativepermittivity": "4.5",
    },
    "silicon_nitride": {
        "density": "3100 [kg/m^3]",
        "youngsmodulus": "250e9 [Pa]",
        "poissonsratio": "0.23",
        "thermalconductivity": "20 [W/(m*K)]",
        "heatcapacity": "700 [J/(kg*K)]",
        "thermalexpansioncoefficient": "2.3e-6 [1/K]",
        "relativepermittivity": "7.5",
    },
    "silicon_dioxide": {
        "density": "2200 [kg/m^3]",
        "youngsmodulus": "70e9 [Pa]",
        "poissonsratio": "0.17",
        "thermalconductivity": "1.4 [W/(m*K)]",
        "heatcapacity": "730 [J/(kg*K)]",
        "thermalexpansioncoefficient": "0.5e-6 [1/K]",
        "relativepermittivity": "3.9",
    },
    "annealed_copper": {
        "density": "8960 [kg/m^3]",
        "youngsmodulus": "110e9 [Pa]",
        "poissonsratio": "0.35",
        "thermalconductivity": "400 [W/(m*K)]",
        "heatcapacity": "385 [J/(kg*K)]",
        "electricconductivity": "5.8e7 [S/m]",
        "relativepermittivity": "1",
        "relativepermeability": "1",
    },
    "soft_iron": {
        "density": "7870 [kg/m^3]",
        "youngsmodulus": "200e9 [Pa]",
        "poissonsratio": "0.29",
        "thermalconductivity": "80 [W/(m*K)]",
        "heatcapacity": "449 [J/(kg*K)]",
        "electricconductivity": "1.0e7 [S/m]",
        "relativepermittivity": "1",
        "relativepermeability": "4000",
    },
    "electrical_steel": {
        "density": "7650 [kg/m^3]",
        "youngsmodulus": "195e9 [Pa]",
        "poissonsratio": "0.30",
        "thermalconductivity": "28 [W/(m*K)]",
        "heatcapacity": "460 [J/(kg*K)]",
        "electricconductivity": "2.0e6 [S/m]",
        "relativepermittivity": "1",
        "relativepermeability": "1500",
    },
    "ndfeb_magnet": {
        "density": "7500 [kg/m^3]",
        "youngsmodulus": "160e9 [Pa]",
        "poissonsratio": "0.24",
        "thermalconductivity": "8.9 [W/(m*K)]",
        "heatcapacity": "440 [J/(kg*K)]",
        "electricconductivity": "6.7e5 [S/m]",
        "relativepermittivity": "1",
        "relativepermeability": "1.05",
    },
    "lithium_metal": {
        "density": "534 [kg/m^3]",
        "youngsmodulus": "4.9e9 [Pa]",
        "poissonsratio": "0.38",
        "thermalconductivity": "84.8 [W/(m*K)]",
        "heatcapacity": "3582 [J/(kg*K)]",
        "electricconductivity": "1.06e7 [S/m]",
        "relativepermittivity": "1",
    },
    "li_pf6_ec_emc": {
        "density": "1250 [kg/m^3]",
        "thermalconductivity": "0.45 [W/(m*K)]",
        "heatcapacity": "1500 [J/(kg*K)]",
        "sigmal": "1.0 [S/m]",
        "relativepermittivity": "30",
    },
    "nmc_cathode": {
        "density": "4650 [kg/m^3]",
        "thermalconductivity": "5.0 [W/(m*K)]",
        "heatcapacity": "900 [J/(kg*K)]",
        "electricconductivity": "5.0 [S/m]",
        "relativepermittivity": "1",
    },
    "pzt_5h": {
        "density": "7500 [kg/m^3]",
        "relpermittivity": ["1704.4", "1704.4", "1433.6"],
        "StressCharge.cE": [
            "1.27205e11[Pa]", "8.02122e10[Pa]", "8.46702e10[Pa]", "0[Pa]", "0[Pa]", "0[Pa]",
            "8.02122e10[Pa]", "1.27205e11[Pa]", "8.46702e10[Pa]", "0[Pa]", "0[Pa]", "0[Pa]",
            "8.46702e10[Pa]", "8.46702e10[Pa]", "1.17436e11[Pa]", "0[Pa]", "0[Pa]", "0[Pa]",
            "0[Pa]", "0[Pa]", "0[Pa]", "2.29885e10[Pa]", "0[Pa]", "0[Pa]",
            "0[Pa]", "0[Pa]", "0[Pa]", "0[Pa]", "2.29885e10[Pa]", "0[Pa]",
            "0[Pa]", "0[Pa]", "0[Pa]", "0[Pa]", "0[Pa]", "2.34742e10[Pa]",
        ],
        "StressCharge.eES": [
            "0[C/m^2]", "0[C/m^2]", "-6.62281[C/m^2]",
            "0[C/m^2]", "0[C/m^2]", "-6.62281[C/m^2]",
            "0[C/m^2]", "0[C/m^2]", "23.2403[C/m^2]",
            "0[C/m^2]", "17.0345[C/m^2]", "0[C/m^2]",
            "17.0345[C/m^2]", "0[C/m^2]", "0[C/m^2]",
            "0[C/m^2]", "0[C/m^2]", "0[C/m^2]",
        ],
        "StressCharge.epsilonrS": ["1704.4", "1704.4", "1433.6"],
        "thermalconductivity": "1.3 [W/(m*K)]",
        "heatcapacity": "440 [J/(kg*K)]",
    },
    "acrylic_pmma": {
        "density": "1190 [kg/m^3]",
        "youngsmodulus": "3.212255e9 [Pa]",
        "poissonsratio": "0.349687",
        "soundspeed": "2080 [m/s]",
        "CpCs.cp": "2080 [m/s]",
        "CpCs.cs": "1000 [m/s]",
        "thermalconductivity": "0.18 [W/(m*K)]",
        "heatcapacity": "1470 [J/(kg*K)]",
    },
    "carbon_steel": {
        "density": "7850 [kg/m^3]",
        "youngsmodulus": "205e9 [Pa]",
        "poissonsratio": "0.29",
        "CpCs.cp": "5849.94 [m/s]",
        "CpCs.cs": "3181.50 [m/s]",
        "thermalconductivity": "44.5 [W/(m*K)]",
        "heatcapacity": "475 [J/(kg*K)]",
    },
    "alumina_epoxy": {
        "density": "2280 [kg/m^3]",
        "youngsmodulus": "2.12867e10 [Pa]",
        "poissonsratio": "0.26593",
        "CpCs.cp": "3400 [m/s]",
        "CpCs.cs": "1920 [m/s]",
    },
    "tungsten_epoxy": {
        "density": "6580 [kg/m^3]",
        "youngsmodulus": "1.04199e10 [Pa]",
        "poissonsratio": "0.31796",
        "CpCs.cp": "1500 [m/s]",
        "CpCs.cs": "775 [m/s]",
    },
}

ELECTROLYTE_CONDUCTIVITY_PROPS: frozenset[str] = frozenset(
    {"sigmal", "electrolyteconductivity", "electrolyteconductivity.sigmal"}
)

MATERIAL_PROPERTY_GROUP_LABELS: dict[str, str] = {
    "RefractiveIndex": "Refractive index",
    "ElectrolyteConductivity": "Electrolyte conductivity",
    "StressCharge": "Stress-charge form",
    "StrainCharge": "Strain-charge form",
    "CpCs": "Pressure-wave and shear-wave speeds",
}

_GROUPED_MATERIAL_PREFIXES: tuple[str, ...] = (
    "RefractiveIndex.",
    "ElectrolyteConductivity.",
    "StressCharge.",
    "StrainCharge.",
    "CpCs.",
)


def _normalize_mat_value(val: Any) -> str | list[str]:
    if isinstance(val, list):
        return [str(v) for v in val]
    return str(val)


def normalize_material_properties(
    properties: dict[str, Any],
) -> tuple[dict[str, str | list[str]], dict[str, str | list[str]], list[str]]:
    """Split Common material properties into 'def' and 'ElectrolyteConductivity' groups.

    For SOFC/userdef expression compatibility (e.g. ``oxide.def.sigmal``) AND native
    ``WaterElectrolyzer`` / ``SecondaryCurrentDistribution`` ``from_mat`` lookup,
    electrolyte conductivity is written into both groups when ``sigmal`` is supplied.
    Preserves tensor/vector ``list[str]`` values and omits dotted group keys from ``def``.
    """
    def_props: dict[str, str | list[str]] = {}
    electrolyte_props: dict[str, str | list[str]] = {}
    warnings: list[str] = []
    for key, val in properties.items():
        clean_key = str(key).strip()
        low = clean_key.lower()
        norm_val = _normalize_mat_value(val)
        if low in ELECTROLYTE_CONDUCTIVITY_PROPS:
            electrolyte_props["sigmal"] = norm_val
            def_props["sigmal"] = norm_val
            if clean_key != "sigmal":
                warnings.append(
                    f"Mapped material property '{clean_key}' to "
                    "ElectrolyteConductivity.sigmal."
                )
        elif clean_key.startswith(_GROUPED_MATERIAL_PREFIXES):
            # Handled via material_property_groups; omit from 'def'.
            continue
        else:
            def_props[clean_key] = norm_val
    return def_props, electrolyte_props, warnings


def normalize_feature_properties(
    physics_interface: str,
    feature_type: str,
    properties: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Normalize electrochemistry/electrolyzer COMSOL 6.4 feature property names and sources."""
    warnings: list[str] = []
    remapped: dict[str, Any] = {}
    is_reaction = "Reaction" in feature_type
    is_electrode_surface = feature_type in {
        "ElectrodeSurface",
        "H2ElectrodeSurface",
        "O2ElectrodeSurface",
    }

    for key, val in properties.items():
        k_str = str(key)
        if is_reaction and k_str == "alpha_a" and "alphaa" not in properties:
            remapped["alphaa"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'alpha_a' to COMSOL 6.4 'alphaa'."
            )
        elif is_reaction and k_str == "alpha_c" and "alphac" not in properties:
            remapped["alphac"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'alpha_c' to COMSOL 6.4 'alphac'."
            )
        elif is_electrode_surface and k_str == "er1.alpha_a" and "er1.alphaa" not in properties:
            remapped["er1.alphaa"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'er1.alpha_a' to COMSOL 6.4 'er1.alphaa'."
            )
        elif is_electrode_surface and k_str == "er1.alpha_c" and "er1.alphac" not in properties:
            remapped["er1.alphac"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'er1.alpha_c' to COMSOL 6.4 'er1.alphac'."
            )
        elif is_electrode_surface and k_str in {"V0", "phis_ext"} and "phisext0" not in properties:
            remapped["phisext0"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property '{k_str}' to 'phisext0'."
            )
        elif is_reaction and k_str == "C_O" and "CO" not in properties:
            remapped["CO"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'C_O' to COMSOL 6.4 'CO'."
            )
        elif is_reaction and k_str == "C_R" and "CR" not in properties:
            remapped["CR"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'C_R' to COMSOL 6.4 'CR'."
            )
        elif is_electrode_surface and k_str == "er1.C_O" and "er1.CO" not in properties:
            remapped["er1.CO"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'er1.C_O' to COMSOL 6.4 'er1.CO'."
            )
        elif is_electrode_surface and k_str == "er1.C_R" and "er1.CR" not in properties:
            remapped["er1.CR"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'er1.C_R' to COMSOL 6.4 'er1.CR'."
            )
        elif (
            (is_reaction and k_str == "ElectrodeKinetics")
            or (is_electrode_surface and k_str == "er1.ElectrodeKinetics")
        ) and str(val) == "ConcentrationDependent":
            remapped[k_str] = "ConcentrationDependentKinetics"
            warnings.append(
                f"Auto-corrected {feature_type} {k_str}='ConcentrationDependent' to "
                "COMSOL 6.4 'ConcentrationDependentKinetics'."
            )
        elif physics_interface == "DilutedSpecies" and k_str == "D_c" and not isinstance(val, list):
            s_val = str(val)
            remapped["D_c"] = [s_val, "0", "0", "0", s_val, "0", "0", "0", s_val]
            warnings.append(
                "Expanded scalar DilutedSpecies 'D_c' to isotropic 3x3 tensor string array."
            )
        elif physics_interface == "DilutedSpecies" and k_str == "species":
            if isinstance(val, list):
                if any(isinstance(item, (bool, int)) for item in val):
                    remapped["species"] = ["1" if bool(item) else "0" for item in val]
                    warnings.append(
                        "Converted DilutedSpecies 'species' array to String[] "
                        "(['1']) to match COMSOL 6.4 Java API overloads."
                    )
                else:
                    remapped["species"] = [str(item) for item in val]
            else:
                remapped["species"] = ["1" if bool(val) and str(val) != "0" else "0"]
                warnings.append(
                    "Wrapped DilutedSpecies 'species' flag as String[] (['1'])."
                )
        elif (
            physics_interface == "DilutedSpecies"
            and k_str in {"c0", "J0", "initc"}
            and not isinstance(val, list)
        ):
            remapped[k_str] = [str(val)]
            warnings.append(
                f"Wrapped scalar DilutedSpecies '{k_str}' as a 1-element String array."
            )
        elif (
            physics_interface in {"SolidMechanics", "Shell", "ElasticWavesTimeExplicit"}
            and feature_type in {"BoundaryLoad", "FaceLoad"}
            and k_str == "LoadType"
            and "forceType" not in properties
        ):
            mapped_lt = "FollowerPressure" if str(val) == "Pressure" else (
                "ForceArea" if str(val) == "ForcePerUnitArea" else val
            )
            remapped["forceType"] = mapped_lt
            warnings.append(
                f"Auto-corrected {feature_type} property 'LoadType' to COMSOL 6.4 'forceType={mapped_lt!r}'."
            )
        elif (
            physics_interface in {"SolidMechanics", "Shell", "ElasticWavesTimeExplicit"}
            and feature_type in {"BoundaryLoad", "FaceLoad"}
            and k_str == "forceType"
            and str(val) in {"Pressure", "ForcePerUnitArea"}
        ):
            mapped_ft = "FollowerPressure" if str(val) == "Pressure" else "ForceArea"
            remapped["forceType"] = mapped_ft
            warnings.append(
                f"Auto-corrected {feature_type} forceType={val!r} to COMSOL 6.4 {mapped_ft!r}."
            )
        elif (
            physics_interface in {"SolidMechanics", "Shell", "ElasticWavesTimeExplicit"}
            and feature_type in {"BoundaryLoad", "FaceLoad"}
            and k_str == "FperArea"
            and "forceReferenceArea" not in properties
        ):
            remapped["forceReferenceArea"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'FperArea' to COMSOL 6.4 'forceReferenceArea'."
            )
        elif (
            physics_interface == "ElasticWavesTimeExplicit"
            and feature_type == "BoundaryLoad"
            and k_str in {"forceReferenceArea", "force"}
            and isinstance(val, list)
            and len(val) == 2
        ):
            remapped[k_str] = [str(val[0]), str(val[1]), "0"]
            warnings.append(
                f"Padded 2-element ElasticWavesTimeExplicit.BoundaryLoad '{k_str}' to length 3 "
                "(COMSOL 6.4 requires a 3-component vector even in 2D)."
            )
        elif (
            physics_interface == "ElasticWavesTimeExplicit"
            and feature_type == "PrescribedVelocity"
            and k_str == "v"
            and isinstance(val, list)
            and len(val) == 2
        ):
            remapped["v"] = [str(val[0]), str(val[1]), "0"]
            warnings.append(
                "Padded 2-element ElasticWavesTimeExplicit.PrescribedVelocity 'v' to length 3 "
                "(COMSOL 6.4 requires a 3-component vector even in 2D)."
            )
        elif (
            physics_interface == "ElasticWavesTimeExplicit"
            and feature_type == "Fracture"
            and k_str == "kPerArea"
            and not isinstance(val, list)
        ):
            sv = str(val)
            remapped["kPerArea"] = [sv] * 9
            warnings.append(
                "Expanded scalar ElasticWavesTimeExplicit.Fracture 'kPerArea' to a 9-element String array."
            )
        elif (
            physics_interface in {"SolidMechanics", "Shell"}
            and feature_type in {"Displacement0", "Displacement1", "Displacement2"}
            and k_str == "Direction"
            and isinstance(val, list)
            and any(isinstance(item, (bool, int)) for item in val)
        ):
            remapped["Direction"] = ["1" if bool(item) else "0" for item in val]
            warnings.append(
                f"Converted {feature_type} 'Direction' flags to COMSOL 6.4 String[] ('0'/'1')."
            )
        elif (
            physics_interface == "Electrostatics"
            and feature_type == "ForceCalculation"
            and k_str in {"name", "force_name"}
            and "ForceName" not in properties
        ):
            remapped["ForceName"] = str(val)
            warnings.append(
                f"Auto-corrected ForceCalculation property '{k_str}' to COMSOL 6.4 'ForceName'."
            )
        elif (
            physics_interface == "Electrostatics"
            and feature_type in {"DomainTerminal", "Terminal"}
            and k_str == "voltage"
            and "V0" not in properties
        ):
            remapped["V0"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'voltage' to COMSOL 6.4 'V0'."
            )
        elif (
            physics_interface == "Electrostatics"
            and feature_type in {"DomainTerminal", "Terminal"}
            and k_str == "type"
            and "TerminalType" not in properties
        ):
            remapped["TerminalType"] = val
            warnings.append(
                f"Auto-corrected {feature_type} property 'type' to COMSOL 6.4 'TerminalType'."
            )
        elif (
            physics_interface == "Electrostatics"
            and feature_type == "GlobalEquations"
            and k_str
            in {
                "name",
                "equation",
                "initialValueU",
                "initialValueUt",
                "description",
                "DependentVariableQuantity",
                "SourceTermQuantity",
            }
            and not isinstance(val, list)
        ):
            remapped[k_str] = [str(val)]
            warnings.append(
                f"Wrapped GlobalEquations '{k_str}' as String[] to match COMSOL 6.4 Java API."
            )
        elif (
            physics_interface == "InductionCurrents"
            and feature_type == "ForceCalculation"
            and k_str in {"name", "force_name"}
            and "ForceName" not in properties
        ):
            remapped["ForceName"] = str(val)
            warnings.append(
                f"Auto-corrected InductionCurrents.ForceCalculation property '{k_str}' to COMSOL 6.4 'ForceName'."
            )
        elif (
            physics_interface == "InductionCurrents"
            and feature_type == "Coil"
            and k_str == "current"
            and "ICoil" not in properties
        ):
            remapped["ICoil"] = val
            warnings.append(
                "Auto-corrected InductionCurrents.Coil property 'current' to COMSOL 6.4 'ICoil'."
            )
        elif (
            physics_interface
            in {
                "SecondaryCurrentDistribution",
                "TertiaryCurrentDistributionNernstPlanck",
                "LithiumIonBatteryMPH",
            }
            and is_electrode_surface
            and k_str in {"Species", "Ms", "rhos"}
            and not isinstance(val, list)
        ):
            remapped[k_str] = [str(val)]
            warnings.append(
                f"Wrapped {feature_type} '{k_str}' as String[] to match COMSOL 6.4 Java API."
            )
        elif (
            is_reaction
            and k_str in {"Species", "Vib"}
            and not isinstance(val, list)
        ):
            remapped[k_str] = [str(val)]
            warnings.append(
                f"Wrapped {feature_type} '{k_str}' as String[] to match COMSOL 6.4 Java API."
            )
        else:
            remapped[k_str] = val

    ordered: dict[str, Any] = {}
    if (
        physics_interface == "HeatTransfer"
        and feature_type == "HeatFluxBoundary"
        and "HeatFluxType" not in remapped
        and ("h" in remapped or "Text" in remapped)
    ):
        ordered["HeatFluxType"] = "ConvectiveHeatFlux"
        warnings.append(
            "Auto-set 'HeatFluxType=\"ConvectiveHeatFlux\"' on HeatTransfer.HeatFluxBoundary "
            "because 'h' or 'Text' was provided."
        )
    if (
        physics_interface == "InductionCurrents"
        and feature_type == "AmperesLawSolid"
    ):
        if "sigma" in remapped and "sigma_mat" not in remapped:
            ordered["sigma_mat"] = "userdef"
            warnings.append(
                "Auto-set 'sigma_mat=\"userdef\"' on InductionCurrents.AmperesLawSolid because explicit 'sigma' was provided."
            )
        if "mur" in remapped and "mur_mat" not in remapped:
            ordered["mur_mat"] = "userdef"
            warnings.append(
                "Auto-set 'mur_mat=\"userdef\"' on InductionCurrents.AmperesLawSolid because explicit 'mur' was provided."
            )
    if (
        physics_interface == "InductionCurrents"
        and feature_type == "Coil"
        and "ICoil" in remapped
        and "CoilExcitation" not in remapped
    ):
        ordered["CoilExcitation"] = "Current"
        warnings.append(
            "Auto-set 'CoilExcitation=\"Current\"' on InductionCurrents.Coil because explicit 'ICoil' was provided."
        )
    if (
        physics_interface == "Electrostatics"
        and feature_type in {"DomainTerminal", "Terminal"}
        and "TerminalType" not in remapped
        and "V0" in remapped
    ):
        ordered["TerminalType"] = "Voltage"
        warnings.append(
            f"Auto-set 'TerminalType=\"Voltage\"' on Electrostatics.{feature_type} "
            "because explicit 'V0' was provided."
        )
    if (
        physics_interface in {"SolidMechanics", "Shell", "ElasticWavesTimeExplicit"}
        and feature_type in {"BoundaryLoad", "FaceLoad"}
        and "forceType" not in remapped
    ):
        if "pressure" in remapped:
            ordered["forceType"] = "FollowerPressure"
            warnings.append(
                f"Auto-set 'forceType=\"FollowerPressure\"' on {physics_interface}.{feature_type} "
                "because explicit 'pressure' was provided."
            )
        elif "forceReferenceArea" in remapped:
            ordered["forceType"] = "ForceArea"
            warnings.append(
                f"Auto-set 'forceType=\"ForceArea\"' on {physics_interface}.{feature_type} "
                "because explicit 'forceReferenceArea' was provided."
            )
    if "D_c" in remapped and "D_c_mat" not in remapped:
        ordered["D_c_mat"] = "userdef"
        warnings.append(
            f"Auto-set 'D_c_mat=\"userdef\"' on {physics_interface}.{feature_type} "
            "because explicit 'D_c' was provided."
        )
    if "sigmal" in remapped and "sigmal_mat" not in remapped:
        ordered["sigmal_mat"] = "userdef"
        warnings.append(
            f"Auto-set 'sigmal_mat=\"userdef\"' on {physics_interface}.{feature_type} "
            "because explicit 'sigmal' was provided."
        )
    if "sigmas" in remapped and "sigmas_mat" not in remapped:
        ordered["sigmas_mat"] = "userdef"
        warnings.append(
            f"Auto-set 'sigmas_mat=\"userdef\"' on {physics_interface}.{feature_type} "
            "because explicit 'sigmas' was provided."
        )
    if "minput_temperature" in remapped and "minput_temperature_src" not in remapped:
        ordered["minput_temperature_src"] = "userdef"
        warnings.append(
            f"Auto-set 'minput_temperature_src=\"userdef\"' on {physics_interface}.{feature_type} "
            "because explicit 'minput_temperature' was provided."
        )

    for key, val in remapped.items():
        ordered[key] = val

    return ordered, warnings


def normalize_physics_properties(
    interface: str,
    properties: dict[str, dict[str, Any]] | None,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Inject safe COMSOL 6.4 physics-level defaults (e.g. WaterElectrolyzer thermodynamics)."""
    warnings: list[str] = []
    props: dict[str, dict[str, Any]] = {
        str(group): dict(vals) for group, vals in (properties or {}).items()
    }

    if interface == "WaterElectrolyzer":
        ders = props.setdefault("DefaultElectrodeReactionSettings", {})
        if "OperationMode" not in ders:
            ders["OperationMode"] = "Electrolyzer"
            warnings.append(
                "Auto-set WaterElectrolyzer.DefaultElectrodeReactionSettings.OperationMode="
                "'Electrolyzer' (COMSOL Java API defaults to 'FuelCell')."
            )
        for gas_group in ("H2GasMixture", "O2GasMixture"):
            mix = props.setdefault(gas_group, {})
            if "H2O" not in mix:
                mix["H2O"] = "1"
                warnings.append(
                    f"Auto-set WaterElectrolyzer.{gas_group}.H2O='1' so Nernst water "
                    "thermodynamics remain physical."
                )

    return props, warnings


def get_material_preset(name: str) -> dict[str, str | list[str]] | None:
    """Return a copy of built-in COMSOL property values for a known preset name."""
    preset = MATERIAL_PRESETS.get(name.strip().lower())
    if preset is None:
        return None
    return {k: (list(v) if isinstance(v, list) else v) for k, v in preset.items()}


def validate_physics_tag(
    interface: str,
    session_mode: str = "client-server",
    comsol_version: str | None = "6.4",
) -> tuple[str, list[str], list[str]]:
    """Resolve physics interface tag and flag COMSOL 6.4 compatibility traps.

    Returns (resolved_tag, warnings, errors).
    """
    warnings: list[str] = []
    errors: list[str] = []
    raw = interface.strip()
    if not raw:
        return "", warnings, ["Physics interface name must not be empty."]

    resolved = raw
    if raw not in VERIFIED_PHYSICS:
        alias = PHYSICS_ALIASES.get(raw.lower())
        if alias is not None:
            warnings.append(
                f"Auto-corrected physics interface tag '{raw}' to Java tag '{alias}'."
            )
            resolved = alias
        else:
            warnings.append(
                f"Physics tag '{raw}' is not in the API registry; "
                "passing through directly to COMSOL Java API."
            )

    if comsol_version and not comsol_version.startswith("6.4") and resolved in VERIFIED_PHYSICS:
        warnings.append(
            f"{resolved} on COMSOL {comsol_version} requires local verification. "
            "Published numerical benchmarks used 6.4."
        )

    if resolved in ("HeatTransfer", "HeatTransferInFluids") and session_mode == "stand-alone":
        ver_note = comsol_version or "6.4"
        if ver_note.startswith("6.4"):
            warnings.append(
                "COMSOL 6.4 stand-alone mode crashes on HeatTransfer due to ASHRAE SQLite/"
                "SLF4J initialization in the embedded JVM. Restart server with "
                "'--session client-server' (default) if initialization fails."
            )

    return resolved, warnings, errors


def material_property_groups(
    properties: dict[str, Any],
) -> dict[str, dict[str, str | list[str]]]:
    """Route grouped material keys (RefractiveIndex, ElectrolyteConductivity, StressCharge, StrainCharge, CpCs).

    Preserves tensor/vector ``list[str]`` values and mirrors ``relativepermittivity`` /
    ``relativepermeability`` to ``relpermittivity`` / ``relpermeability`` in ``def``.
    """
    groups: dict[str, dict[str, str | list[str]]] = {}
    for key, value in properties.items():
        clean = str(key).strip()
        norm_val = _normalize_mat_value(value)
        if clean.startswith(_GROUPED_MATERIAL_PREFIXES):
            grp_name, prop_name = clean.split(".", 1)
            groups.setdefault(grp_name, {})[prop_name] = norm_val
        elif clean.lower() in ELECTROLYTE_CONDUCTIVITY_PROPS:
            groups.setdefault("def", {})["sigmal"] = norm_val
            groups.setdefault("ElectrolyteConductivity", {})["sigmal"] = norm_val
        else:
            def_grp = groups.setdefault("def", {})
            def_grp[clean] = norm_val
            if not isinstance(norm_val, list):
                if clean == "relativepermittivity":
                    def_grp.setdefault("relpermittivity", norm_val)
                elif clean == "relativepermeability":
                    def_grp.setdefault("relpermeability", norm_val)
                elif clean == "relpermittivity":
                    def_grp.setdefault("relativepermittivity", norm_val)
                elif clean == "relpermeability":
                    def_grp.setdefault("relativepermeability", norm_val)
    return groups


def boundary_property_target(feature_type: str, key: str) -> tuple[str | None, str]:
    """Route only the default Electrode Reaction child. Preserve other Java keys."""
    if feature_type == "ElectrodeSurface" and key.startswith("er1."):
        return "er1", key[4:]
    return None, key


def validate_boundary_tag(
    physics_interface: str,
    feature_type: str,
    *,
    dim: int | None = None,
) -> tuple[str, list[str]]:
    """Resolve common LLM hallucinated boundary/domain feature tags."""
    warnings: list[str] = []
    raw = feature_type.strip()
    if physics_interface == "HeatTransferInFluids":
        physics_interface = "HeatTransfer"
    aliases = BOUNDARY_ALIASES.get(physics_interface, {})
    verified = VERIFIED_BOUNDARY_FEATURES.get(physics_interface, {})

    if raw in verified:
        return raw, warnings

    low = raw.lower()
    if physics_interface == "SolidMechanics" and dim in (0, 1, 2, 3):
        if low in {"prescribeddisplacement", "prescribed_displacement"} and dim in (0, 1, 2):
            resolved_dim = f"Displacement{dim}"
            warnings.append(
                f"Auto-corrected {physics_interface} feature '{raw}' (dim={dim}) to Java tag '{resolved_dim}'."
            )
            return resolved_dim, warnings
        if low in {"springfoundation", "spring_foundation", "elasticfoundation", "elastic_foundation"} and dim in (1, 2, 3):
            resolved_dim = f"SpringFoundation{dim}"
            warnings.append(
                f"Auto-corrected {physics_interface} feature '{raw}' (dim={dim}) to Java tag '{resolved_dim}'."
            )
            return resolved_dim, warnings
    elif physics_interface == "Shell" and dim in (1, 2):
        if low in {"prescribeddisplacement", "prescribed_displacement"}:
            resolved_dim = f"Displacement{dim}"
            warnings.append(
                f"Auto-corrected {physics_interface} feature '{raw}' (dim={dim}) to Java tag '{resolved_dim}'."
            )
            return resolved_dim, warnings

    alias = aliases.get(low)
    if alias is not None:
        warnings.append(
            f"Auto-corrected {physics_interface} feature '{raw}' to Java tag '{alias}'."
        )
        return alias, warnings

    return raw, warnings


def export_verified_tags_doc() -> str:
    """Render the legacy tag catalog with per-interface version notes and pitfalls as JSON for MCP resource clients."""
    payload = {
        "comsol_version": "6.4",
        "recommended_session_mode": "client-server",
        "scope": "Legacy tag catalog. Version notes are not numerical validation. "
                 "See comsol://api/capabilities for benchmark coverage.",
        "verified_physics": VERIFIED_PHYSICS,
        "physics_aliases": PHYSICS_ALIASES,
        "verified_boundary_features": VERIFIED_BOUNDARY_FEATURES,
        "boundary_aliases": BOUNDARY_ALIASES,
        "verified_multiphysics": VERIFIED_MULTIPHYSICS,
        "study_types": STUDY_TYPES,
        "material_presets": list(MATERIAL_PRESETS.keys()),
        "known_client_api_pitfalls": [
            "COMSOL 6.4 HeatTransfer crashes in stand-alone mode; use client-server.",
            "Use propertyGroup('def') for ordinary properties, RefractiveIndex for n/ki, and ElectrolyteConductivity for sigmal.",
            "Selection types drop the 'Selection' suffix: Box, Ball, Explicit, Cylinder.",
            "Ball selection radius property is 'r', not 'radius'; entitydim must be a string.",
            "ThermalExpansion must be added as a sub-feature of SolidMechanics lemm1.",
            "Electrochemistry ElectrodeReaction uses 'alphaa'/'alphac' (no underscores).",
            "WaterElectrolyzer dependent variables are physics-scoped (we.phil, we.phis, we.Ilx, we.itot).",
            "WaterElectrolyzer Java API defaults to OperationMode='FuelCell' and H2O='0' in gas mixtures; set OperationMode='Electrolyzer' and H2O='1' for physical reversible potentials.",
            "WaterElectrolyzer and SecondaryCurrentDistribution studies normally start with CurrentDistributionInitialization before Stationary.",
            "Transport of Diluted Species Java interface tag is 'DilutedSpecies' (not 'TransportOfDilutedSpecies'), boundary flux tag is 'FluxBoundary' (not 'Flux'), 'species' expects String[] (['1']) rather than boolean[], and 'D_c' expects a 9-element tensor String[].",
            "Concentration-dependent ORR kinetics in SecondaryCurrentDistribution uses ElectrodeKinetics='ConcentrationDependentKinetics' with 'CO'/'CR' (no underscores), and conservative 2D boundary O2 flux is 'tds.ntflux_c'.",
            "SolidMechanics uses 'SymmetrySolid' (not 'Symmetry'), 'Displacement2'/'Displacement1'/'Displacement0' (not 'PrescribedDisplacement'), 'SpringFoundation2'/'SpringFoundation3' (not 'SpringFoundation'), and BoundaryLoad forceType='ForceArea'|'FollowerPressure' (not 'Pressure'). Reaction force integration uses 'solid.RFz' (or 'reacf(w)'), not 'solid.Tz'.",
            "High-aspect-ratio thin 3D laminates (such as PV glass-EVA-Si-backsheet stacks) require mesh_build(method='swept') rather than FreeTet, and large deflections (w_max > 0.5*h) require geometricNonlinearity=True on the Stationary step.",
            "Moving Mesh (DeformingDomain/Symmetry/FixedBoundary) in COMSOL 6.4 requires comp.defineAllFrames(True) before calling 2-argument comp.common().create(tag, javaType) (passing 'geom1' as a 3rd arg fails).",
            "ElectromechanicalForces requires Solid_physics and Electrostatics_physics (not Structure_physics).",
            "ElectromechanicalForces selection is read-only and auto-derived from the intersection of Solid_physics and Electrostatics_physics domains; do not call mp.selection().set().",
            "Global electrostatic energy is 'es.intWe' (not 'es.We', which is energy density J/m^3).",
            "Surface Maxwell stress integration on air-solid interfaces must use 'es.dnTz' (air-side); 'es.unTz', 'up(es.dnTz)', and 'down(es.dnTz)' silently evaluate to 0.0 N.",
            "DomainTerminal set to V0=0 yields es.C11=NaN (0/0); compute capacitance from a driven terminal (V0 != 0) or 2*es.intWe/V^2.",
            "COMSOL 6.4 Electrostatics defaults all domains to FreeSpace (eps_r=1), silently ignoring material relativepermittivity unless ChargeConservationSolid (epsilonr_mat='from_mat') is added on the dielectric domain.",
            "In COMSOL 6.4, comp.physics().create('mf', 'MagneticFields', ...) throws an exception; use 'InductionCurrents' (mf), 'MagnetostaticsNoCurrents' (mfnc), or RF 'ElectromagneticWaves' (emw).",
            "InductionCurrents defaults all domains to FreeSpace, silently ignoring solid electrical conductivity and relative permeability unless AmperesLawSolid is added on conducting/magnetic domains.",
            "ElectrodepositionSecondary and ElectrodepositionTertiaryNP reject 'ElectrodeSurface' in COMSOL 6.4; use 'DepositingElectrodeSurface'. SecondaryCurrentDistribution / TertiaryCurrentDistributionNernstPlanck / LithiumIonBatteryMPH use 'ElectrodeSurface' with Species/Ms/rhos as String[].",
            "Deformed Geometry nodes (DeformingDomainDeformedGeometry, PrescribedNormalMeshVelocityDeformedGeometry, PrescribedNormalMeshDisplacementDeformedGeometry) require comp.defineAllFrames(True) before 2-arg comp.common().create(tag, javaType).",
            "2D axisymmetric dataset revolution for 3D native renders uses type 'Revolve2D' (not 'Revolution2D').",
            "InductionCurrents.Coil and ElectromagneticWaves read 'relpermittivity'/'relpermeability' in propertyGroup('def'); material_define mirrors both long and short keys automatically.",
            "In 2D axisymmetric models, IntSurface('mf.Qrh') and IntLine('ht.ntflux') do NOT auto-multiply by 2*pi*r; integrate '2*pi*r*expr' explicitly.",
            "TertiaryCurrentDistributionNernstPlanck ElectrodeReaction defaults i0Type='MassActionLaw' (reading 'i0_ref', default 5e-3 A/m^2) and ignores 'i0' unless 'i0_ref' is set or i0Type='userdef'.",
            "RF Impedance boundary materials require explicit dim=2 boundary selection via mat.selection().geom(geom_tag, 2) before selecting faces (with surfaceImpedanceDefinition='fromMaterial').",
            "Transient pressure acoustics Java tag in COMSOL 6.4 is 'TransientPressureAcoustics' (actd), NOT 'PressureAcousticsTransient'. For dG-FEM explicit ultrasonics use 'ElasticWavesTimeExplicit' (elte) and 'PressureAcousticsTimeExplicit' (pate).",
            "In ElasticWavesTimeExplicit (elte), use 'PrescribedVelocity' (not 'Velocity'), 'Symmetry' (not 'SymmetrySolid'), and 3-component vectors for 'forceReferenceArea' / 'v' even in 2D. Add Damping under eltem1 (not top-level elte).",
            "AcousticStructureBoundaryTimeExplicit initializes with an EMPTY selection [] in COMSOL 6.4; call mp.selection().all() before reading/solving.",
            "In 2D plane-strain piezoelectric ultrasonic models, create comp.coordSystem().create(tag, geom_tag, 'VectorBase') (NOT 'BaseVectorSystem') with outofplane='1' and base=[['1','0','0'],['0','0','1'],['0','1','0']]; omitting outofplane='1' silently yields elte.vel = 0 m/s. StressCharge.eES must use COMSOL column-major ordering (18 entries).",
            "Coordinate-system absorbing layers use 'AbsorbingLayer' or 'PML' (NOT 'PerfectlyMatchedLayer') under comp.coordSystem().create(tag, geom_tag, type).",
            "In COMSOL 6.4, propertyGroup('def').relativepermittivity is scalar-only and rejects vector/tensor lists ('期望为标量值'); anisotropic permittivity uses def.relpermittivity (3-elem diagonal or 9-elem matrix) and StressCharge.epsilonrS.",
            "max(), min(), and if() evaluate to 0 on boundaries via the client API.",
        ],
    }
    return json.dumps(payload, indent=2)
