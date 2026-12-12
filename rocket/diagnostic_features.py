"""Time-integrated diagnostic features on accepted solver nodes and midpoints."""
import math
import numpy as np

FEATURE_VERSION = 'accepted-midpoint-linear-crossing-v1'


def exposure_integrals(times, angles, pressures, threshold=math.radians(5.)):
    """Return duration above threshold (s) and ∫q sin(alpha) dt (Pa s).

    Linear threshold crossings avoid counting an entire step for a brief spike.
    The integration grid is independent of the GUI/CSV output sampling step.
    """
    times, angles, pressures = map(np.asarray, (times, angles, pressures))
    if len(times) < 2:
        return 0., 0.
    dt = np.diff(times)
    if np.any(dt < 0) or not all(np.isfinite(x).all() for x in (times, angles, pressures)):
        raise ValueError('Diagnostic integration requires finite, ordered samples')
    a, b = angles[:-1]-threshold, angles[1:]-threshold
    fraction = ((a > 0) & (b > 0)).astype(float)
    crossing = (a > 0) != (b > 0)
    fraction[crossing] = np.maximum(a[crossing], b[crossing]) / np.abs(b[crossing]-a[crossing])
    impulse = np.sum(dt*(pressures[:-1]*np.sin(angles[:-1])+pressures[1:]*np.sin(angles[1:]))/2)
    return float(np.sum(dt*fraction)), float(impulse)
