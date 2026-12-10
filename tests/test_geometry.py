import copy
import math
from pathlib import Path
import tempfile
import unittest
from scipy.integrate import quad

from rocket.geometry import (NOSE_SHAPES, nose_radius, nose_volume,
                             nose_wetted_area, nose_cp, contraction, body_radius)
from rocket.aerodynamics import GeometryDrag, stability_components
from rocket.project import default_project, validate_project, save_project, load_project, ProjectError
from rocket.motor import build_motor
from rocket.kernel import integrate_flight


class GeometryTests(unittest.TestCase):
    def test_profiles_volume_surface_and_cp_against_quadrature(self):
        for shape in NOSE_SHAPES:
            for length in (.0125,.025,.1,.18,.4):
                with self.subTest(shape=shape,length=length):
                    b=default_project()['body'];b.update(nose_shape=shape,nose_length_m=length)
                    r=b['diameter_m']/2
                    if shape=='ellipsoid':
                        radius=lambda t:r*math.sin(t)
                        x=lambda t:length*(1-math.cos(t))
                        dr=lambda t:r*math.cos(t)
                        dx=lambda t:length*math.sin(t)
                        end=math.pi/2
                    else:
                        radius=(lambda t:r*t) if shape=='conical' else (lambda t:r*t*(2-t))
                        x=lambda t:length*t
                        dr=(lambda t:r) if shape=='conical' else (lambda t:2*r*(1-t))
                        dx=lambda t:length
                        end=1.
                    volume=quad(lambda t:math.pi*radius(t)**2*dx(t),0,end,epsabs=1e-13)[0]
                    area=quad(lambda t:2*math.pi*radius(t)*math.hypot(dx(t),dr(t)),0,end,epsabs=1e-13)[0]
                    cp=quad(lambda t:x(t)*2*math.pi*radius(t)*dr(t),0,end,epsabs=1e-13)[0]/(math.pi*r*r)
                    self.assertAlmostEqual(nose_volume(b)/volume,1.,places=10)
                    self.assertAlmostEqual(nose_wetted_area(b)/area,1.,places=9)
                    self.assertAlmostEqual(nose_cp(b),cp,places=12)
                    self.assertEqual(nose_radius(b,0),0.)
                    self.assertAlmostEqual(nose_radius(b,length),r)

    def test_contraction_retains_negative_normal_gradient_and_reduced_base(self):
        p=default_project();b=p['body']
        b.update(transition_length_m=.02,aft_diameter_m=.035,powered_base_diameter_m=.024)
        validate_project(p)
        t=contraction(b);components=stability_components(b)
        self.assertLess(components[-1][0],0.)
        self.assertAlmostEqual(components[-1][0],2*(.7**2-1))
        self.assertAlmostEqual(components[-1][1],t.position_m+t.length_m*(t.fore_radius_m+2*t.aft_radius_m)/(3*(t.fore_radius_m+t.aft_radius_m)))
        aero=GeometryDrag(p)
        unpowered=aero.coefficients(0,1e6,False);powered=aero.coefficients(0,1e6,True)
        self.assertAlmostEqual(unpowered.base,.12*.7**2)
        self.assertAlmostEqual(powered.base,.12*(.7**2-(.024/.05)**2))
        expected=.12*(1-.7**2)*(3-.02/(.05-.035))/2
        self.assertAlmostEqual(unpowered.transition_pressure,expected)

    def test_fins_can_mount_after_contraction_with_local_interference_radius(self):
        p=default_project();p['body'].update(transition_length_m=.1,transition_position_m=.4,aft_diameter_m=.035)
        validate_project(p)
        self.assertAlmostEqual(body_radius(p['body'],.7),.0175)
        original=stability_components(default_project()['body'])[1][0]
        self.assertLess(stability_components(p['body'])[1][0],original)

    def test_invalid_transition_geometry_and_crossing_fin_are_rejected(self):
        for change in ({'nose_shape':'unknown'}, {'transition_length_m':-.1},
                       {'transition_length_m':.1,'aft_diameter_m':.06},
                       {'transition_length_m':.1,'transition_position_m':.8,'aft_diameter_m':.035},
                       {'transition_length_m':.1,'transition_position_m':.65,'aft_diameter_m':.035},
                       {'transition_position_m':float('nan')}, {'aft_diameter_m':True}):
            with self.subTest(change=change):
                p=default_project();p['body'].update(change)
                with self.assertRaises(ProjectError):validate_project(p)

    def test_schema_two_migrates_and_schema_three_round_trips(self):
        p=default_project();p['schema_version']=2
        for key in ('nose_shape','transition_length_m','transition_position_m','aft_diameter_m'):
            p['body'].pop(key)
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'legacy.json';save_project(p,path);migrated=load_project(path)
            self.assertEqual(migrated['schema_version'],3)
            self.assertEqual(migrated['body']['nose_shape'],'conical')
            migrated['body'].update(nose_shape='ellipsoid',transition_length_m=.04,aft_diameter_m=.04)
            save_project(migrated,path)
            self.assertEqual(load_project(path),migrated)

    def test_drag_components_close_and_shape_curve_is_continuous(self):
        for shape in NOSE_SHAPES:
            p=default_project();p['body'].update(nose_shape=shape,transition_length_m=.04,aft_diameter_m=.04)
            aero=GeometryDrag(p)
            for mach in (0,.2,.799999,.8,.800001,.95,.975,1.,1.2,1.4,2.):
                cd=aero.coefficients(mach,3e6)
                total=cd.friction+cd.nose_pressure+cd.nose_wave+cd.fin_pressure+cd.base+cd.launch_lug+cd.transition_pressure
                self.assertAlmostEqual(cd.total,total,places=13)
                self.assertTrue(math.isfinite(cd.total) and cd.total>0)
            for boundary in (.8,.95,.975,1.,1.2):
                self.assertLess(abs(aero.coefficients(boundary-1e-8,3e6).total-aero.coefficients(boundary+1e-8,3e6).total),1e-6)

    def test_zero_length_rail_releases_at_liftoff_and_lands(self):
        p=default_project();p['launch']['rail_length_m']=0.
        validate_project(p)
        result=integrate_flight(p,build_motor(p),retain_samples=False)
        self.assertEqual(result['status'],'landed')
        lift=next(e for e in result['events'] if e['event']=='liftoff')
        exit=next(e for e in result['events'] if e['event']=='rail_exit')
        self.assertAlmostEqual(lift['time_s'],exit['time_s'],places=10)
        self.assertEqual(exit['altitude_m'],0.)
