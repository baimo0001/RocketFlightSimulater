import math
import unittest
from rocket.attitude import rotation_parameters
from tools.validate_3d import isolated_rotation


class RotationTests(unittest.TestCase):
    def test_full_vector_channel_matches_damped_oscillator_frequency_and_envelope(self):
        result=isolated_rotation()
        self.assertLess(result['max_angle_error_rad'],1e-7)
        self.assertLess(result['period_relative_error'],1e-6)

    def test_linear_damping_ratio_velocity_and_density_scaling_without_jet(self):
        components=((2.,.12),(10.,.7))
        a=rotation_parameters(1000.,.002,50.,components,.45,.01)
        b=rotation_parameters(4000.,.002,100.,components,.45,.01)
        c=rotation_parameters(500.,.002,50.,components,.45,.01)
        self.assertAlmostEqual(a.damping_ratio,b.damping_ratio)
        self.assertAlmostEqual(b.natural_frequency_rad_s,2*a.natural_frequency_rad_s)
        self.assertAlmostEqual(c.damping_ratio,a.damping_ratio/math.sqrt(2))
