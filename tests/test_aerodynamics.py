import copy
import json
from pathlib import Path
import unittest
import numpy as np
from rocket.aerodynamics import Aerodynamics,ConstantDrag,GeometryDrag,aerodynamic_curve
from rocket.pipeline import run_project
from rocket.project import default_project
from rocket.models import build_models,FlightModels
from rocket.flight import simulate
from rocket.spatial import simulate_spatial
from rocket.motor import build_motor
from rocket.atmosphere import AirState


class AerodynamicsTests(unittest.TestCase):
    def geometry(self):
        p=default_project();p['body']['drag_model']='geometry'
        return p,Aerodynamics(p)

    def test_component_accounting_and_continuity_through_transonic_region(self):
        p,aero=self.geometry()
        for mach in np.linspace(0,2,101):
            drag=aero.coefficients(float(mach),2e6)
            self.assertAlmostEqual(drag.total,drag.body_friction+drag.fin_friction+drag.nose_pressure+drag.nose_wave+
                                   drag.fin_leading+drag.fin_trailing+drag.base+drag.launch_lug+drag.fin_interference,places=12)
            self.assertTrue(np.isfinite(drag.total));self.assertGreater(drag.total,0)
        for mach in (.8,.9,.95,1.,1.05,1.2,1.3):
            self.assertLess(abs(aero.coefficients(mach-1e-7,2e6).total-aero.coefficients(mach+1e-7,2e6).total),1e-5)
        self.assertGreater(aero.coefficients(1.05,2e6).nose_wave,aero.coefficients(.3,2e6).nose_wave)

    def test_reynolds_roughness_fin_edges_and_motor_base_are_physical_inputs(self):
        p,aero=self.geometry()
        self.assertGreater(aero.coefficients(.2,1e4).friction,aero.coefficients(.2,1e6).friction)
        rough=copy.deepcopy(p);rough['body']['surface_roughness_m']=500e-6
        self.assertGreater(Aerodynamics(rough).coefficients(.2,2e6).friction,aero.coefficients(.2,2e6).friction)
        plume=copy.deepcopy(p);plume['body']['powered_base_diameter_m']=.024
        self.assertLess(Aerodynamics(plume).coefficients(.2,2e6,True).base,aero.coefficients(.2,2e6,False).base)
        airfoil=copy.deepcopy(p);airfoil['body']['fin_profile']='airfoil'
        self.assertEqual(Aerodynamics(airfoil).coefficients(.2,2e6).fin_trailing,0.)
        lug=copy.deepcopy(p);lug['body']['launch_lug_count']=2
        self.assertGreater(Aerodynamics(lug).coefficients(.2,2e6).launch_lug,0)

    def test_all_six_native_openrocket_apogees_and_cd_traces(self):
        from verify_openrocket import scenarios
        refs=json.loads((Path(__file__).parent/'fixtures/openrocket_23_09_six_cases.json').read_text())
        summaries={r['case']:r for r in refs['summary'] if r['mode']=='native_extended_barrowman'}
        for name,p in scenarios():
            with self.subTest(case=name):
                p['body']['drag_model']='geometry'
                flight=run_project(p)['flight'];samples=flight['samples']
                self.assertLess(abs(flight['summary']['apogee_m']/summaries[name]['openrocket_apogee_m']-1),.05)
                rows=[r for r in refs['ascent_trajectories'][name+'_native'] if r['cd'] is not None and r['velocity_m_s']>1]
                cd=np.interp([r['time_s'] for r in rows],[s['time_s'] for s in samples],[s['cd_body'] for s in samples])
                weights=np.array([r['velocity_m_s']**2 for r in rows]);weights/=np.sum(weights)
                ref=np.array([r['cd'] for r in rows])
                relative=np.sqrt(np.sum(weights*(cd-ref)**2))/np.sum(weights*ref)
                self.assertLess(relative,.05)

    def test_both_entry_points_use_the_same_injected_models_and_global_k(self):
        p=default_project();p['body']['drag_scale']=1.6
        motor=build_motor(p);models=build_models(p)
        one=simulate(p,motor,models=models)
        spatial=simulate_spatial(p,motor,{},models=models)
        self.assertAlmostEqual(one['summary']['apogee_m'],spatial['apogee_m'],places=10)
        self.assertAlmostEqual(one['summary']['flight_time_s'],spatial['flight_time_s'],places=10)
        self.assertAlmostEqual(one['samples'][100]['cd_body'],.8)
        class ThinAir:
            def at(self,altitude):
                air=models.atmosphere.at(altitude)
                return AirState(air.density*.1,air.pressure,air.temperature,air.sound_speed)
        replaced=FlightModels(ThinAir(),models.wind,models.aerodynamics,models.recovery)
        self.assertGreater(simulate(p,motor,models=replaced)['summary']['apogee_m'],one['summary']['apogee_m'])
