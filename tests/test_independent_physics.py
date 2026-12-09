import unittest
from tools.verify_physics import verify_all


class IndependentPhysicsTests(unittest.TestCase):
    def test_invariants_closed_forms_and_independent_planar_rk4(self):
        report=verify_all()
        self.assertLess(report['vacuum_invariants']['max_rodrigues_axis_error'],1e-8)
        self.assertLess(report['constant_torque']['max_pitch_angle_error_rad'],1e-8)
        self.assertLess(report['parachute_transient']['max_height_error_m'],1e-7)
        self.assertLess(report['independent_planar_rk4']['convergence'][-1]['regular_grid_error'],1e-5)
