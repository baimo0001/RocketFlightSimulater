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


@dataclass(frozen=True)
class Chute:
    name: str
    mode: str
    delay_s: float
    deploy_altitude_m: float
    area_m2: float
    drag_coefficient: float
    inflation_time_s: float = .5
    opening_coefficient: float = 1.5

    def scheduled_time(self, apogee, burnout, motor_delay, altitude_time=None):
        trigger={'apogee':apogee, 'altitude':altitude_time,
                 'motor_delay':None if motor_delay is None else burnout+motor_delay}.get(self.mode)
        if trigger is not None:
            return trigger+self.delay_s
        return math.inf

    def fraction(self, elapsed):
        if elapsed < 0:
            return 0.
        u = min(1., elapsed/self.inflation_time_s) if self.inflation_time_s > 0 else 1.
        return u*u*(3-2*u)


class RecoverySystem:
    """Pure two-stage CdA law; event state is owned by each integration, not here."""
    def __init__(self, config):
        self.mode = config['mode']
        self.replace_drogue = config.get('main_replace_drogue', True)
        keys = ('mode','delay_s','deploy_altitude_m','area_m2','drag_coefficient',
                'inflation_time_s','opening_coefficient')
        values = {k:config[k] for k in keys if k in config}
        self.chutes = [Chute('primary', **values)] if self.mode != 'none' else []
        main = config.get('main', {})
        if self.chutes and main.get('enabled', False):
            self.chutes.append(Chute('main', **{k:main[k] for k in keys}))

    def cd_area_at(self, time_s, deployments):
        total = 0.
        for chute in self.chutes:
            fraction = chute.fraction(time_s-deployments.get(chute.name, math.inf))
            if chute.name == 'main' and self.replace_drogue:
                total *= 1-fraction
            total += fraction*chute.area_m2*chute.drag_coefficient
        return total
