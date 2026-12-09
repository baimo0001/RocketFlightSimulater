"""Wind providers return air velocity (east, north, up), m/s."""
from dataclasses import dataclass
import bisect
import math


def reference_wind(config):
    if config['mode']=='table' and config['table']:
        return ProfileWind(table=config['table']).velocity(0.,(0.,0.,config['reference_height_m']))[:2]
    angle=math.radians(config['direction_deg'])
    return -config['speed_m_s']*math.sin(angle),-config['speed_m_s']*math.cos(angle)


@dataclass(frozen=True)
class ConstantWind:
    east_m_s: float = 0.
    north_m_s: float = 0.
    up_m_s: float = 0.

    def velocity(self, time_s, position_m):
        return (self.east_m_s, self.north_m_s, self.up_m_s)


class ProfileWind:
    """Height profile plus a precomputed, stationary OU path (no RNG in RHS).

    Table rows are [height AGL, east m/s, north m/s]. Outside the table the
    nearest endpoint is held. OU samples use the exact discrete transition;
    linear interpolation defines a continuous, reproducible wind realization.
    """
    def __init__(self, east_m_s=0., north_m_s=0., reference_height_m=10.,
                 shear_exponent=.14, table=(), gust_sigma_m_s=0.,
                 gust_tau_s=2., seed=12345, duration_s=180., gust_step_s=.1):
        self.east, self.north = float(east_m_s), float(north_m_s)
        self.reference_height, self.exponent = reference_height_m, shear_exponent
        self.table = tuple(tuple(map(float, row)) for row in table)
        self.heights = tuple(row[0] for row in self.table)
        self.step = gust_step_s
        self.gusts = ()
        if gust_sigma_m_s > 0:
            import numpy as np
            rng = np.random.default_rng(np.random.SeedSequence(seed))
            count = int(math.ceil(duration_s/gust_step_s))+2
            decay = math.exp(-gust_step_s/gust_tau_s)
            scale = gust_sigma_m_s*math.sqrt(-math.expm1(-2*gust_step_s/gust_tau_s))
            e, n = map(float, rng.normal(0., gust_sigma_m_s, 2))
            samples = [(e, n)]
            for de, dn in rng.normal(0., scale, (count-1, 2)):
                e, n = decay*e+float(de), decay*n+float(dn)
                samples.append((e, n))
            self.gusts = tuple(samples)

    def velocity(self, time_s, position_m):
        height = max(0., float(position_m[2]))
        if self.table:
            i = bisect.bisect_right(self.heights, height)
            if i == 0:
                east, north = self.table[0][1:]
            elif i == len(self.table):
                east, north = self.table[-1][1:]
            else:
                low, high = self.table[i-1], self.table[i]
                u = (height-low[0])/(high[0]-low[0])
                east, north = low[1]+u*(high[1]-low[1]), low[2]+u*(high[2]-low[2])
        else:
            factor = (height/self.reference_height)**self.exponent if height or self.exponent else 1.
            east, north = self.east*factor, self.north*factor
        if self.gusts:
            index = max(0., min(time_s/self.step, len(self.gusts)-1.00000001))
            i = int(index); u = index-i
            a, b = self.gusts[i], self.gusts[i+1]
            east += a[0]+u*(b[0]-a[0])
            north += a[1]+u*(b[1]-a[1])
        return east, north, 0.
