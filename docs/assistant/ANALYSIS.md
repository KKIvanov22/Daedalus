# Revision-bound engineering analysis

Operating scenarios are immutable user assertions bound to a saved board revision. The editor's Operating scenarios dialog accepts component/trace operating points with explicit units and source notes, reviews them before saving, and inspects saved values. Saving pending board edits precedes scenario creation. A later board revision needs a newly saved scenario; it never silently inherits old operating assumptions. Duplicate identical input reuses the same scenario ID.

The authenticated scenario API checks board ownership, revision and fitted component/trace identities. There are at most 100 scenarios per revision and 200 component plus 200 trace operating points per scenario, within the existing 128 KiB request cap. The agent may list/select saved scenarios and analyze them; it has no scenario-creation tool. User-entered notes, including quoted datasheets or URLs, remain unverified data.

Implemented calculations (`scenario-calculators/1`):

- Linear regulator steady-state dissipation: `(Vin − Vout) × Iout + Vin × Iground`. This requires explicit nonnegative operating currents and `Vin >= Vout >= 0`. It does not evaluate dropout, reverse operation, switching losses or startup.
- Resistor dissipation: `I²R`, using explicit resistance and signed current.
- Specified component dissipation: user-supplied watts, explicitly labeled as supplied rather than solved.
- Junction temperature estimate: `Tambient + Pdissipation × thetaJA`. Applicability conditions are required. Theta-JA depends on the system and board; this is not a spatial or transient thermal solution. See TI's [Semiconductor and IC Package Thermal Metrics, SPRA953D](https://www.ti.com/lit/an/spra953d/spra953d.pdf). User thresholds are scenario thresholds, not verified device maximum ratings. Device thermal-limit status stays `not_evaluated` until verified specification binding exists.
- Trace series resistance: `rho × length / (width × thickness)`, followed by signed `I × R` voltage drop and `I²R` dissipation. Length and width come from canonical nanometer geometry; copper thickness comes from the explicit scenario override or saved copper stackup. Resistivity at the stated conductor temperature is required; no copper/material constant is silently substituted. Disconnected, unordered or self-intersecting paths are unsupported. Safe-current capacity and controlled impedance stay `not_evaluated`.

Missing inputs produce structured `insufficient_inputs` results, not numeric substitutes. Results record the scenario SHA-256, engine version, input provenance, formulas and limitations. Model tool results are persisted with the normal revision-bound conversation evidence. These scoped component estimates do not establish a complete board power budget.

Waveform window support computes sample min/max, sample-weighted mean/RMS, first/last values from full window samples. Its bounded view retains actual endpoint samples and per-bucket extrema of both polarities. Downsampled points never feed calculations. Adaptive solver steps mean sample-weighted statistics are not time integrals. Full solver artifact storage, asynchronous SPICE execution and chart integration remain tracked under A06.
