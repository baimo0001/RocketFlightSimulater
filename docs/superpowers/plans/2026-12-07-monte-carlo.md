# Monte Carlo Landing Dispersion Implementation Plan

> **For agentic workers:** Use executing-plans for the controller and dispatching-parallel-agents for the explicitly isolated file domains below. Record progress here and in ignored validation/v130-progress.md.

**Goal:** Deliver repeatable parallel landing dispersion with editable inputs, honest sample statistics, GUI/CLI exports, and three native v1.3.0 releases.
**Architecture:** Separate prescribed-attitude spatial flight, sampling/process orchestration, statistics/reporting and a Tk controller. Existing vertical solver and asynchronous PlotCanvas remain intact.
**Tech Stack:** Python 3.10+, numpy/scipy, multiprocessing spawn, Tk/Matplotlib, existing PyInstaller release matrix.
**Spec:** docs/superpowers/specs/2026-12-07-monte-carlo.md (all exact signatures and data contracts).

## Global Constraints
- User authorised implementation, pushes and publication without more confirmation.
- No numerical changes to existing vertical flight; no new mandatory dependencies.
- Three native platforms and frozen multi-process execution must pass before publication.
- Only valid landings enter ellipse/risk denominators, failures stay visible.
- Independent agents edit only owned files; controller owns integration and commits.

## Review Focus
- Frozen spawn workers cannot recursively start GUI or parse child arguments.
- Cancellation and closing must stop active workers without later Tk access.
- Zero/collinear landings and all-invalid outcomes must not emit fake ellipses/NaNs.
- Meteorological wind direction, rail reaction and relative-air drag must agree.
- HTML, KML and CSV exports must preserve data and safely encode user text.

### Task 1: Spatial flight (independent domain)
Files: rocket/spatial.py; tests/test_spatial.py.
- [ ] Write failing physical reference tests: zero wind/tilt vs vertical solver,
      tilt/no-wind displacement, north/east wind signs, rail constraint,
      deployment modes, no liftoff, truncation, cancellation and density/mass effects.
- [ ] Implement the full event-driven translational flight contract from the spec.
- [ ] Check convergence at two integration steps and meaningful reference cases.

### Task 2: Statistics and export (independent domain)
Files: rocket/dispersion_stats.py, rocket/dispersion_report.py,
tests/test_dispersion_report.py (includes statistics tests).
- [ ] Failing tests for empirical ellipse coverage, degenerate points, invalid
      filtering, recovery count, risk hit denominators and rank correlation.
- [ ] Implement summary, plots, CSV/JSON/HTML/PNG/SVG and optional geographic
      GeoJSON/KML/map export using the exact result schema in the spec.
- [ ] Verify finite JSON, escaping, coordinate directions and exported data.

### Task 3: GUI (independent domain)
Files: rocket/dispersion_ui.py, tests/test_dispersion_gui.py;
minimal hooks in rocket/gui.py only. No edits to app.py/report.py/plot_view.py.
- [ ] Failing tests for run/cancel/progress/results, config errors/save/load,
      existing-window reuse, export snapshot and closing while computing.
- [ ] Implement the specified Toplevel using headless runner and existing
      PlotCanvas for all three graphs; use a queue and a Tk-free worker closure.
- [ ] Explicitly dispose owned Tk resources on close and verify callback safety.

### Task 4: Orchestration and integration (controller)
Files: rocket/dispersion.py, tests/test_dispersion.py, app.py, rocket/report.py,
rocket/__init__.py, tools/ci_tests.py, tools/smoke_package.py, build scripts/CI
only as needed, user documentation and release notes.
- [ ] Failing tests for configuration validation, deterministic independent
      sampling, spawn-worker equivalence, cancellation, explicit failures.
- [ ] Implement worker cache, bounded parallel submissions and truthful totals.
- [ ] CLI/freeze_support, plot dispatch, GUI-test isolation and package smoke.
- [ ] Baseline + all regressions + numerical matrix; 500/1000-trial measurement.
- [ ] Whole-change review and fix relevant findings; GUI and frozen-binary smoke.
- [ ] Push/tag v1.3.0, await native 3-platform checks, verify published archives
      and hashes, and install the verified Windows build with previous backup.
