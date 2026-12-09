"""Wind providers return air velocity (east, north, up), m/s."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ConstantWind:
    east_m_s: float = 0.
    north_m_s: float = 0.
    up_m_s: float = 0.

    def velocity(self, time_s, position_m):
        return (self.east_m_s, self.north_m_s, self.up_m_s)
