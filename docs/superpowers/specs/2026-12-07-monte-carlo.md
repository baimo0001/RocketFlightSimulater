# Monte Carlo landing dispersion, v1.3.0

Build the requested repeatable, parallel landing simulation and ship Windows
x64, Intel macOS and Apple Silicon macOS packages. The user has authorised
implementation, pushing and publishing without further confirmation.

## Model and meaning

The existing solver is one-dimensional. Keep that validated workflow intact;
add a six-state east/north/up translation solver for Monte Carlo, sharing
`build_motor`, the atmosphere and the existing mass definition. Integrate pad,
rail, powered flight, coast, deployment and landing. Constrain motion to the
rail until its length is reached. After rail exit prescribe the thrust axis
along the original rail, and use vector drag relative to the horizontal wind.
Use body CdA plus parachute CdA after deployment. Gravity acts vertically.
Density and total instantaneous mass receive independent sampled multipliers.
This is a subsonic, flat-ground, constant-wind, prescribed-attitude model; no
weathercocking, tumbling, terrain or gust history is inferred. Display these
assumptions where results are read. Existing vertical results remain unchanged.

Use a local east/north landing plot in metres with the launch point, centroid,
95% sample-coverage ellipse and user-defined circular risk zones. The ellipse
is NOT a confidence interval for the mean or an assured real safety boundary.
Calibrate its Mahalanobis radius using the ceil(.95*n) order statistic, and
report actual sample coverage. Handle coincident and collinear points.
Only valid, subsonic, statically stable landed trials enter landing statistics;
show all other outcomes and incomplete/cancelled totals separately. Deployment
statistics use valid landed trials which actually deployed, with their count.

## Public interfaces (shared implementation contract)

`rocket.spatial.simulate_spatial(project, motor, environment, cancel=None)`
returns scalar fields `status`, `valid_subsonic`, `east_m`, `north_m`,
`apogee_m`, `deployment_altitude_m` (None if absent), `flight_time_s`,
`max_mach`, `rail_exit_speed_m_s` and `warnings`. Positions are None unless
status is landed. Cancelled computation raises ProjectError('计算已取消').
`environment` has `wind_east_m_s`, `wind_north_m_s`, `thrust_factor`,
`mass_factor`, `density_factor`, `tilt_east_deg`, `tilt_north_deg`.
The rail unit vector is normalize([tan(tilt_east_deg),tan(tilt_north_deg),1]).
The caller folds nominal tilt/azimuth and the two independent tilt errors
into these effective axis angles before calling. Cache invariant motor/mass
data inside a worker; integrate each complete trial, not a fabricated offset.

`rocket.dispersion.default_config()` returns a new dict:
```
trials=500, seed=12345, workers=0 (auto, max 4),
wind_speed_mean_m_s=3, wind_speed_std_m_s=1,
wind_direction_mean_deg=0, wind_direction_std_deg=10,
thrust_error_pct=3, mass_error_pct=2, density_error_pct=3,
rail_tilt_deg=0, rail_azimuth_deg=0, rail_error_deg=.5,
latitude_deg=None, longitude_deg=None, risk_zones=[]
```
Wind direction is meteorological FROM: 0 north, 90 east. Wind speed is
nonnegative truncated normal (rejection sampling, not clipping), direction is
wrapped normal, and percentage errors and per-axis rail errors are uniform
within the stated +/- bounds. Factors remain positive. Nominal rail tilt is
0..15 degrees and effective tilt is limited to 20 degrees. Density error is a
multiplier on density, not a temperature error. Trials 1..20000, integer seed
0..2**32-1, workers 0..16. Geographic coordinates are both absent or both
present, latitude -85..85 and longitude -180..180. Risk zones are a list of
at most 20 dictionaries `{name, east_m, north_m, radius_m}` with positive radius.

`validate_config(config)` validates and returns a fresh merged config or raises
ProjectError with a useful Chinese field label; reject unknown keys, NaN,
infinity, booleans as numbers, fractional counts and impossible ranges.
`sample_inputs(config)` returns N dictionaries in a fixed order, deterministic
for seed independently of worker count. Each dictionary contains wind speed,
direction, east/north components, thrust/mass/density factors and effective
east/north tilt angles (keys above). `run_dispersion(project, config=None,
cancel=None, progress=None)` is headless and never touches Tk. The callback
`progress(completed, requested)` runs on the caller's thread.
Use spawn-context processes on all OSes, bounded in-flight work and a shared
worker cancellation event. Cache each worker's deterministic motor/analysis.
Return completed rows on cancellation with `cancelled=True`, not fictional
remaining trials. Sort rows by one-based `index`, preserving seed identity.

Each row contains `index`, `inputs`, `valid`, `status`, `east_m`, `north_m`,
`apogee_m`, `deployment_altitude_m`, `flight_time_s`, `max_mach`, and `error`.
`valid` requires landed, valid_subsonic and positive initial/burnout stability.
Numerical failures become explicit invalid rows; cancellation is not a failure.

Result envelope: `version`, `created_at`, `project`, `config`, `model`,
`trials` (rows), `summary`, `requested`, `completed`, `cancelled`, `elapsed_s`,
`workers`. JSON values are finite or None; never emit NaN/Infinity.

`rocket.dispersion_stats.summarize_trials(rows, config)` returns:
- `counts`: requested, completed, valid_landings, failed, non_landed,
  invalid_model, no_deployment (of valid landings).
- `center`: {east_m,north_m} or None; `max_distance_m`, `radius95_m` or None.
- `ellipse`: {center_east_m,center_north_m,semi_major_m,semi_minor_m,
  angle_deg,coverage,target,rank} or None. Angle is counterclockwise from east.
- `deployment`: {count,mean_m,std_m,p05_m,p50_m,p95_m,min_m,max_m} or None.
- `risks`: [{name,hits,total,fraction,ci95_low,ci95_high,east_m,north_m,radius_m}].
  Risk fractions condition on valid landings and explicitly state denominator.
- `sensitivity`: [{parameter,label,east_rho,north_rho,distance_rho,score}].
  Spearman ranks, descending max absolute correlation; use wind components
  rather than discontinuous compass angles. Constant inputs yield no NaNs.
  These are associations, not causal variance contributions.

`rocket.dispersion_report.make_figure(result, kind)` supports
`dispersion_scatter`, `dispersion_deployment`, `dispersion_sensitivity` and
returns a Matplotlib Figure. `export_dispersion(result, directory)` saves
UTF-8 trials.csv, result.json, report.html, and PNG/SVG plots. If launch
coordinates exist, also save landing.geojson, landing.kml and map.html using
a documented local spherical coordinate conversion. The HTML map may use
pinned Leaflet/OpenStreetMap online tiles, but all other exports work offline.
No real water/road/crowd classification is claimed: users enter risk circles.
Escape project/zone names and embedded JSON in HTML/KML. The root report's
`make_figure` routes these three kinds to this module so existing PlotCanvas
keeps rendering off the Tk thread and supports zoom/pan/SVG saving.

## UI, execution and delivery

`rocket.dispersion_ui.DispersionWindow(app)` owns a Toplevel and gets the
current project snapshot via app.get_project() only when starting. App exposes
a Chinese `落点散布` entry; reuse/lift an existing window and close it when
App closes. Editable config, save/load JSON config, seed, trial count, worker
count, optional launch coordinates and risk circles. Run/cancel, determinate
progress, outcome counts, statistics, three plots and export. Never block Tk:
coordinator on a thread, worker progress through queue, images on the existing
render executor, owned variables/images released on Tk. Worker closures must
not capture widgets or App. Result's project/config snapshot remains visible
and exportable after later parameter edits; do not label it as a fresh run.

CLI: `app.py --monte-carlo N --seed S --workers W --mc-config settings.json
--project rocket.json --export output_dir`. Existing --run still works.
Put multiprocessing.freeze_support at the executable entry point before
argparse or any GUI creation. Native smoke must exercise a frozen executable
with multiple spawn workers, reproducibility, exports and GUI integration.
Measure a real 500/1000-trial workload before giving a runtime promise.
