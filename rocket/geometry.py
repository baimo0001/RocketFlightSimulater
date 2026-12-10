"""Axisymmetric profiles shared by stability, drag and the design preview.

Coordinates start at the nose tip. The transition is a single conical
contraction, with optional straight tubing after it. Nose definitions follow
Niskanen (2013), Appendix A; the parabolic shape is the full parabola (k=1).
"""
import math
from typing import NamedTuple

NOSE_SHAPES = {'conical': '圆锥', 'parabolic': '抛物线（κ=1）', 'ellipsoid': '半椭圆'}
GEOMETRY_DEFAULTS = dict(nose_shape='conical', transition_length_m=0.,
                         transition_position_m=None, aft_diameter_m=None)


class Contraction(NamedTuple):
    position_m: float
    length_m: float
    fore_radius_m: float
    aft_radius_m: float

    @property
    def end_m(self):
        return self.position_m + self.length_m


def contraction(body):
    length = body.get('transition_length_m', 0.)
    if length <= 0:
        return None
    position = body.get('transition_position_m')
    if position is None:
        position = body['length_m'] - length
    diameter = body.get('aft_diameter_m')
    return Contraction(position, length, body['diameter_m']/2,
                       (body['diameter_m'] if diameter is None else diameter)/2)


def nose_radius(body, position):
    u = max(0., min(1., position/body['nose_length_m']))
    radius = body['diameter_m']/2
    shape = body.get('nose_shape', 'conical')
    if shape == 'ellipsoid':
        return radius*math.sqrt(max(0., u*(2-u)))
    if shape == 'parabolic':
        return radius*u*(2-u)
    return radius*u


def body_radius(body, position):
    if position < body['nose_length_m']:
        return nose_radius(body, position)
    transition = contraction(body)
    if transition is None or position <= transition.position_m:
        return body['diameter_m']/2
    u = max(0., min(1., (position-transition.position_m)/transition.length_m))
    return transition.fore_radius_m + u*(transition.aft_radius_m-transition.fore_radius_m)


def nose_volume(body):
    fraction = {'conical': 1/3, 'parabolic': 8/15, 'ellipsoid': 2/3}[body.get('nose_shape', 'conical')]
    return math.pi*(body['diameter_m']/2)**2*body['nose_length_m']*fraction


def nose_cp(body):
    # Integration by parts: x_cp = L - integral(A(x) dx)/A_base.
    fraction = {'conical': 2/3, 'parabolic': 7/15, 'ellipsoid': 1/3}[body.get('nose_shape', 'conical')]
    return body['nose_length_m']*fraction


def nose_wetted_area(body):
    radius, length = body['diameter_m']/2, body['nose_length_m']
    shape = body.get('nose_shape', 'conical')
    if shape == 'conical':
        return math.pi*radius*math.hypot(length, radius)
    if shape == 'ellipsoid':
        if abs(length-radius) < 1e-8*radius:
            return 2*math.pi*radius*radius
        if length > radius:
            e = math.sqrt(1-(radius/length)**2)
            return math.pi*radius*radius*(1+length/(radius*e)*math.asin(e))
        e = math.sqrt(1-(length/radius)**2)
        return math.pi*radius*radius*(1+(length/radius)**2/e*math.atanh(e))
    c = 2*radius/length
    if c < .001:
        integral = 2/3+c*c/15-c**4/140+c**6/504
    else:
        root = math.sqrt(1+c*c)
        i0 = (root+math.asinh(c)/c)/2
        i2 = (c*root*(1+2*c*c)-math.asinh(c))/(8*c**3)
        integral = i0-i2
    return 2*math.pi*radius*length*integral


def body_wetted_area(body):
    d, length, nose = (body[k] for k in ('diameter_m', 'length_m', 'nose_length_m'))
    transition = contraction(body)
    if transition is None:
        # Keep the original cone/cylinder calculation bit-for-bit for regressions.
        return math.pi*d*(length-nose) + nose_wetted_area(body)
    r1, r2 = transition.fore_radius_m, transition.aft_radius_m
    return (nose_wetted_area(body) + 2*math.pi*r1*(transition.position_m-nose)
            + math.pi*(r1+r2)*math.hypot(transition.length_m, r1-r2)
            + 2*math.pi*r2*(length-transition.end_m))


def profile_points(body, points=65):
    """Include transition corners exactly; never smooth a conical shoulder away."""
    nose = body['nose_length_m']
    xs = {nose*i/(points-1) for i in range(points)}
    xs.add(body['length_m'])
    transition = contraction(body)
    if transition:
        xs.update((transition.position_m, transition.end_m))
    return [(x, body_radius(body, x)) for x in sorted(xs)]
