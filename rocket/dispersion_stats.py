"""Report both screened landings and the full numerical landing population."""

from math import atan2, ceil, cos, degrees, isfinite, radians, sin, sqrt

import numpy as np
from scipy.stats import rankdata


_COVERAGE = 0.95
_WILSON_Z = 1.959963984540054
_PARAMETERS = {
    "wind_east_m_s": "向东风速",
    "wind_north_m_s": "向北风速",
    "thrust_factor": "推力系数",
    "mass_factor": "质量系数",
    "density_factor": "空气密度系数",
    "tilt_east_deg": "东向导轨倾角",
    "tilt_north_deg": "北向导轨倾角",
    'wind_shear_exponent':'风切指数','gust_sigma_m_s':'阵风标准差',
    'temperature_offset_k':'温度偏差','cg_shift_m':'重心偏差','cd_factor':'轴向阻力倍率',
    'deployment_delay_offset_s':'开伞延时偏差','parachute_factor':'降落伞 CdA 倍率',
    'thrust_tilt_east_deg':'东向推力偏角','thrust_tilt_north_deg':'北向推力偏角',
}


def valid_landings(rows):
    return [row for row in numerical_landings(rows) if row["valid"]]


def numerical_landings(rows):
    """Include flagged trajectories, but never invent endpoints for failures."""
    return [row for row in rows if row['status'] == 'landed' and not row.get('error')
            and all(isinstance(row.get(key), (int, float)) and isfinite(row[key])
                    for key in ('east_m', 'north_m'))]


def ellipse_coverage(ellipse, points):
    """Coverage of an existing ellipse in another population, including rank 0/1."""
    if ellipse is None or not len(points):
        return None
    offsets = points - [ellipse['center_east_m'], ellipse['center_north_m']]
    angle = radians(ellipse['angle_deg'])
    projected = offsets @ np.array([[cos(angle), -sin(angle)], [sin(angle), cos(angle)]])
    axes = np.array([ellipse['semi_major_m'], ellipse['semi_minor_m']])
    tolerance = max(1., float(np.max(np.abs(points))), float(axes.max())) * 64 * np.finfo(float).eps
    nonzero = axes > 0
    within_plane = np.all(np.abs(projected[:, ~nonzero]) <= tolerance, axis=1)
    radii = np.linalg.norm(projected[:, nonzero] / axes[nonzero], axis=1)
    return float(np.mean(within_plane & (radii <= 1. + 64 * np.finfo(float).eps)))


def landing_population(rows, config):
    points = np.array([(r['east_m'], r['north_m']) for r in rows], dtype=float).reshape(-1, 2)
    distances = np.hypot(points[:, 0], points[:, 1])
    ellipse = prediction_ellipse(points,method='split') if len(points) else None
    return dict(count=len(points), ellipse=ellipse,
        max_distance_m=float(distances.max()) if len(points) else None,
        radius95_m=_coverage_threshold(distances) if len(points) else None,
        bounds={key: float(function(points[:, axis])) for key, axis, function in (
            ('east_min_m', 0, np.min), ('east_max_m', 0, np.max),
            ('north_min_m', 1, np.min), ('north_max_m', 1, np.max))} if len(points) else None,
        risks=[_risk(zone, points) for zone in config['risk_zones']])


def _coverage_threshold(values):
    index = ceil(_COVERAGE * len(values)) - 1
    return float(np.partition(values, index)[index])


def _ellipse(points):
    # Center relative to one point so identical coordinates stay exactly rank zero.
    offsets = points - points[0]
    mean_offset = offsets.mean(axis=0)
    center = points[0] + mean_offset
    centered = offsets - mean_offset
    _, scales, axes = np.linalg.svd(centered, full_matrices=False)
    rank_tol = scales[0] * max(centered.shape) * np.finfo(float).eps
    rank = int(np.count_nonzero(scales > rank_tol))

    semiaxes = [0.0, 0.0]
    angle = 0.0
    coverage = 1.0
    if rank:
        # Divide principal coordinates by their singular values. The common
        # covariance normalization cancels when converting the radius to metres.
        radii = np.linalg.norm((centered @ axes[:rank].T) / scales[:rank], axis=1)
        radius = _coverage_threshold(radii)
        tolerance = radius * 16 * np.finfo(float).eps
        coverage = float(np.count_nonzero(radii <= radius + tolerance) / len(points))
        semiaxes[:rank] = [radius * float(scale) for scale in scales[:rank]]
        angle = degrees(atan2(axes[0, 1], axes[0, 0])) % 180.0
    return {
        "center_east_m": float(center[0]), "center_north_m": float(center[1]),
        "semi_major_m": semiaxes[0], "semi_minor_m": semiaxes[1], "angle_deg": angle,
        "coverage": coverage, "target": _COVERAGE, "rank": rank,
    }


def prediction_ellipse(points,method='loo'):
    """LOO studentized scores with a full-sample shape, or two explicit controls.

    The LOO plug-in set is approximate. Only split conformal keeps calibration
    data independent of the fitted centre and covariance. Keep the order fixed
    before seeing the observations. The two dimensional F law assumes Gaussian
    draws. A descriptive fallback does not imply predictive coverage.
    """
    points=np.asarray(points,float)
    n=len(points)
    if not n:return None
    if method not in ('loo','gaussian','split'):raise ValueError(method)
    p=2
    fit=points[:max(3,n//5)] if method=='split' else points
    m=len(fit)
    count=n-m if method=='split' else n
    order=ceil((count+1)*_COVERAGE)
    fallback=lambda:dict(_ellipse(points),method='descriptive',predictive=False,
                         threshold_squared=None,order=None,fit_n=n)
    if m<=p or (method!='gaussian' and order>count):return fallback()
    offsets=fit-fit[0]
    mean=offsets.mean(axis=0)
    center=mean+fit[0]
    centered=offsets-mean
    _,s,axes=np.linalg.svd(centered,full_matrices=False)
    if s[-1]<=s[0]*max(centered.shape)*np.finfo(float).eps:return fallback()
    if method=='gaussian':
        from scipy.stats import f
        limit=p*(m+1)*(m-1)/(m*(m-p))*f.ppf(_COVERAGE,p,m-p)
        order=None
    else:
        if method=='split':
            scores=(m-1)*np.sum((((points[m:]-center)@axes.T)/s)**2,axis=1)
        else:
            # Sherman-Morrison deletion of each row, including the shifted mean.
            h=np.sum(((centered@axes.T)/s)**2,axis=1)
            denom=1.-m*h/(m-1)
            scores=np.full(n,np.inf)
            np.divide((m-2)*(m/(m-1))**2*h,denom,out=scores,
                      where=denom>64*np.finfo(float).eps)
        limit=float(np.partition(scores,order-1)[order-1])
        if not isfinite(limit) or limit<=0:return fallback()
    radii=s*np.sqrt(limit/(m-1))
    result=dict(center_east_m=float(center[0]),center_north_m=float(center[1]),
                semi_major_m=float(radii[0]),semi_minor_m=float(radii[1]),
                angle_deg=degrees(atan2(axes[0,1],axes[0,0]))%180.,target=_COVERAGE,rank=p,
                method=method,order=order,threshold_squared=float(limit),predictive=True,fit_n=m)
    result['coverage']=ellipse_coverage(result,points)
    return result


def _deployment(rows):
    altitudes = [row["deployment_altitude_m"] for row in rows if row["deployment_altitude_m"] is not None]
    if not altitudes:
        return None
    p05, p50, p95 = np.percentile(altitudes, [5, 50, 95])
    return {
        "count": len(altitudes), "mean_m": float(np.mean(altitudes)), "std_m": float(np.std(altitudes)),
        "p05_m": float(p05), "p50_m": float(p50), "p95_m": float(p95),
        "min_m": float(min(altitudes)), "max_m": float(max(altitudes)),
    }


def _risk(zone, points):
    with np.errstate(over="ignore"):
        distances = np.hypot(points[:, 0] - zone["east_m"], points[:, 1] - zone["north_m"])
    hits = int(np.count_nonzero(distances <= zone["radius_m"]))
    total = len(points)
    fraction = low = high = None
    if total:
        fraction = hits / total
        z2 = _WILSON_Z ** 2
        scale = 1.0 + z2 / total
        center = (fraction + z2 / (2 * total)) / scale
        half_width = _WILSON_Z * sqrt((fraction * (1.0 - fraction) + z2 / (4 * total)) / total) / scale
        low = 0.0 if hits == 0 else center - half_width
        high = 1.0 if hits == total else center + half_width
    return {**zone, "hits": hits, "total": total, "fraction": fraction, "ci95_low": low, "ci95_high": high}


def _normalized_ranks(values):
    ranks = rankdata(values)
    centered = ranks - ranks.mean()
    length = np.linalg.norm(centered)
    return centered / length if length else None


def _sensitivity(rows, points, distances):
    outputs = [_normalized_ranks(values) for values in (points[:, 0], points[:, 1], distances)]
    associations = []
    for parameter, label in _PARAMETERS.items():
        if not all(parameter in row['inputs'] for row in rows):continue
        ranks = _normalized_ranks([row["inputs"][parameter] for row in rows])
        correlations = [
            None if ranks is None or outcome is None else float(np.clip(ranks @ outcome, -1, 1))
            for outcome in outputs
        ]
        east, north, distance = correlations
        associations.append({
            "parameter": parameter, "label": label,
            "east_rho": east, "north_rho": north, "distance_rho": distance,
            "score": max((abs(value) for value in correlations if value is not None), default=0.0),
        })
    return sorted(associations, key=lambda item: item["score"], reverse=True)


def ellipse_area(rows, *, all_landings=False):
    landed=numerical_landings(rows) if all_landings else valid_landings(rows)
    if len(landed)<3:return None,len(landed)
    ellipse=prediction_ellipse(np.array([(r['east_m'],r['north_m']) for r in landed]),method='split')
    return float(np.pi*ellipse['semi_major_m']*ellipse['semi_minor_m']),len(landed)


def summarize_trials(rows, config):
    """Summarize completed rows and retain the original requested count."""
    landed = valid_landings(rows)
    failed = non_landed = invalid_model = 0
    for row in rows:
        if row["status"] == "failed" or row["error"]:
            failed += 1
        elif row["status"] != "landed":
            non_landed += 1
        elif not row["valid"]:
            invalid_model += 1

    points = np.array([(row["east_m"], row["north_m"]) for row in landed], dtype=float).reshape(-1, 2)
    distances = np.hypot(points[:, 0], points[:, 1])
    ellipse = prediction_ellipse(points,method='split') if landed else None
    deployment = _deployment(landed)
    all_landed = numerical_landings(rows)
    all_points = np.array([(r['east_m'], r['north_m']) for r in all_landed], dtype=float).reshape(-1, 2)
    from .validity import summarize_diagnostics
    from .notice_rates import from_landings
    def count_by(key,states):
        return {state:sum((r.get('assessment') or {}).get(key,'unassessed')==state for r in all_landed)
                for state in states}
    low=[r for r in landed if (r.get('assessment') or {}).get('error_risk')=='low']
    damping={}
    if config.get('damping_uncertainty'):
        for law in ('linear','reference'):
            selected=[r for r in all_landed if r['inputs'].get('aero_damping')==law]
            damping[law]=dict(count=len(selected), **{
                k:float(np.mean([r[k] for r in selected])) if selected else None
                for k in ('east_m','north_m')})
    return {
        'damping_groups':damping,
        'model_notice_rates':from_landings(all_landed),
        'layers':dict(numerical=len(all_landed),in_scope=len(landed),
                      error_risk=count_by('error_risk',('low','high','unassessed')),
                      calibration=count_by('calibration_state',('inside','outside','unassessed'))),
        'low_risk':landing_population(low,config),
        'validity': summarize_diagnostics(rows),
        'all_landings': landing_population(all_landed, config),
        'selection': {
            'valid_fraction_completed': len(landed) / len(rows) if rows else None,
            'valid_fraction_landed': len(landed) / len(all_landed) if all_landed else None,
            'valid_ellipse_coverage_all_landings': ellipse_coverage(ellipse, all_points),
        },
        "counts": {
            "requested": config["trials"], "completed": len(rows), "valid_landings": len(landed),
            "failed": failed, "non_landed": non_landed, "invalid_model": invalid_model,
            "no_deployment": len(landed) - (deployment["count"] if deployment else 0),
        },
        "center": {"east_m": ellipse["center_east_m"], "north_m": ellipse["center_north_m"]} if ellipse else None,
        "max_distance_m": float(distances.max()) if landed else None,
        "radius95_m": _coverage_threshold(distances) if landed else None,
        "ellipse": ellipse,
        "deployment": deployment,
        "risks": [_risk(zone, points) for zone in config["risk_zones"]],
        "sensitivity": _sensitivity(landed, points, distances) if landed else [],
    }
