"""Recovery law; deployment events are located by the shared kernel."""
import math
from dataclasses import dataclass


@dataclass(frozen=True)
class InstantParachute:
    mode: str
    delay_s: float
    deploy_altitude_m: float
    area_m2: float
    drag_coefficient: float

    def scheduled_time(self, apogee_time):
        return apogee_time+self.delay_s if self.mode == 'apogee' and apogee_time is not None else math.inf

    def altitude_trigger(self, apogee_time):
        return self.deploy_altitude_m if self.mode == 'altitude' and apogee_time is not None else None

    def cd_area(self, elapsed_since_deployment_s):
        return self.area_m2*self.drag_coefficient if elapsed_since_deployment_s >= 0 else 0.
