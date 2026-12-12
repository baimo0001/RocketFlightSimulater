"""Scalar translation and non-rolling attitude equations, with injected models."""
import math
import inspect
from .aerodynamics import AeroCoefficients, DragEstimate, stability_coefficients
from .atmosphere import dynamic_viscosity, G0
from .mass import MassModel
from .attitude import rotation_parameters


def unit(x,y,z):
    length=math.sqrt(x*x+y*y+z*z)
    return (x/length,y/length,z/length) if length>1e-15 else (0.,0.,1.)


class FlightDynamics:
    def __init__(self,p,motor,env,models,rail,deployments):
        self.p,self.motor,self.env,self.models=p,motor,env,models
        self.rail,self.deployments=rail,deployments
        self.mass=models.mass or MassModel(p,motor,env.get('mass_factor',1.),env.get('cg_shift_m',0.))
        self.area=math.pi*p['body']['diameter_m']**2/4
        self.scale=p['body']['drag_scale']*env.get('cd_factor',1.)
        self.tf=env.get('thrust_factor',1.);self.mode=p['attitude']['mode']
        self.cna,self.cp=stability_coefficients(p['body'])
        self.supports_powered=False
        if hasattr(models.aerodynamics,'coeffs'):
            try:
                inspect.signature(models.aerodynamics.coeffs).bind(0.,0.,0.,powered=False)
                self.supports_powered=True
            except (TypeError,ValueError):pass

    def evaluate(self,t,y,on_rail=False,details=False):
        p,models=self.p,self.models
        x,n,z,vx,vy,vz,ae,an,au,we,wn,wu=map(float,y)
        ae,an,au=unit(ae,an,au);parallel=we*ae+wn*an+wu*au
        we,wn,wu=we-parallel*ae,wn-parallel*an,wu-parallel*au
        air=models.atmosphere.at(min(20000.,max(-500.,p['launch']['altitude_m']+z)))
        wind=models.wind.velocity(t,(x,n,z));re,rn,ru=vx-wind[0],vy-wind[1],vz-wind[2]
        speed=math.sqrt(re*re+rn*rn+ru*ru);q=.5*air.density*speed*speed
        deployed=any(at<=t+1e-10 for at in self.deployments.values())
        # A is quasi-static, with no rotational ODE or artificial time constant.
        if self.mode=='A' and not on_rail and not deployed and speed>p['attitude']['freeze_speed_m_s']:
            ae,an,au=re/speed,rn/speed,ru/speed
            we=wn=wu=0.
        mach=speed/air.sound_speed;reynolds=air.density*speed*p['body']['length_m']/dynamic_viscosity(air.temperature)
        dot=min(1.,max(-1.,(ae*re+an*rn+au*ru)/speed)) if speed>1e-12 else 1.
        alpha=math.acos(dot);thrust,remaining,pressure=self.motor.at(t);thrust*=self.tf
        if hasattr(models.aerodynamics,'coeffs'):
            coeff=(models.aerodynamics.coeffs(mach,reynolds,alpha,powered=thrust>0) if self.supports_powered
                   else models.aerodynamics.coeffs(mach,reynolds,alpha))
            if not isinstance(coeff,AeroCoefficients):coeff=AeroCoefficients(*coeff)
            if coeff.drag is None:coeff=coeff._replace(drag=DragEstimate(coeff.axial,0.,0.,0.,0.,reynolds))
        else:
            drag=models.aerodynamics.coefficients(mach,reynolds,thrust>0)
            coeff=AeroCoefficients(drag.total,self.cna,self.cp,drag)
        mass=self.mass.at(t)
        gravity=getattr(models.atmosphere,'gravity',lambda h:G0)(p['launch']['altitude_m']+z)
        recovery=models.recovery
        chute=recovery.cd_area_at(t,self.deployments) if hasattr(recovery,'cd_area_at') else recovery.cd_area(t-self.deployments.get('primary',math.inf))
        be,bn,bu=unit(1-ae*ae,-ae*an,-ae*au)
        ce,cn,cu=an*bu-au*bn,au*be-ae*bu,ae*bn-an*be
        settings=p['attitude']
        te=math.tan(math.radians(settings['thrust_tilt_east_deg']+self.env.get('thrust_tilt_east_deg',0.)))
        tn=math.tan(math.radians(settings['thrust_tilt_north_deg']+self.env.get('thrust_tilt_north_deg',0.)))
        tx,ty,tz=unit(ae+te*be+tn*ce,an+te*bn+tn*cn,au+te*bu+tn*cu);tx,ty,tz=thrust*tx,thrust*ty,thrust*tz
        ne=nn=nu=0.
        if deployed or self.mode=='fixed':
            factor=-.5*air.density*(self.scale*coeff.axial*self.area+chute)*speed
            fe,fn,fu=factor*re,factor*rn,factor*ru
        else:
            pe,pn,pu=re-speed*dot*ae,rn-speed*dot*an,ru-speed*dot*au
            perpendicular=math.sqrt(pe*pe+pn*pn+pu*pu)
            if perpendicular>1e-10:
                normal=-q*self.area*coeff.normal_gradient*alpha/perpendicular
                ne,nn,nu=normal*pe,normal*pn,normal*pu
            axial=q*self.area*self.scale*coeff.axial*(1. if dot>=0 else -1.)
            fe,fn,fu=-axial*ae+ne,-axial*an+nn,-axial*au+nu
        ax,ay,az=(tx+fe)/mass.mass_kg,(ty+fn)/mass.mass_kg,(tz+fu)/mass.mass_kg-gravity
        dae=dan=dau=dwe=dwn=dwu=0.;arm=coeff.cp_m-mass.cg_m
        components=(models.aerodynamics.normal_components(mach,reynolds,alpha)
                    if hasattr(models.aerodynamics,'normal_components') else ((coeff.normal_gradient,coeff.cp_m),))
        nozzle=p['motor']['nozzle_position_m'] if p['motor']['nozzle_position_m'] is not None else p['body']['length_m']
        rotation=rotation_parameters(q,self.area,speed,components,mass.cg_m,mass.inertia_kg_m2,
            mass.mass_flow_kg_s,nozzle,
            settings['pitch_damping_factor'],settings['jet_damping_factor'])
        natural=rotation.natural_frequency_rad_s
        if hasattr(models.aerodynamics, 'normal_stiffness_components'):
            tangent = models.aerodynamics.normal_stiffness_components(mach, reynolds, alpha)
            stiffness = q*self.area*sum(gradient*(position-mass.cg_m) for gradient, position in tangent)
            natural = max(natural, math.sqrt(abs(stiffness)/mass.inertia_kg_m2))
        if not on_rail and not deployed:
            if self.mode=='B':
                dae,dan,dau=wn*au-wu*an,wu*ae-we*au,we*an-wn*ae
                # r_cp=-arm*a. Stable CP aft of CG rotates a toward v_rel.
                me,mn,mu=arm*(au*nn-an*nu),arm*(ae*nu-au*ne),arm*(an*ne-ae*nn)
                damping=rotation.damping_nms_rad
                oe,on=settings['thrust_offset_east_m'],settings['thrust_offset_north_m'];lever=nozzle-mass.cg_m
                le,ln,lu=-lever*ae+oe*be+on*ce,-lever*an+oe*bn+on*cn,-lever*au+oe*bu+on*cu
                me+=ln*tz-lu*ty;mn+=lu*tx-le*tz;mu+=le*ty-ln*tx
                projection=me*ae+mn*an+mu*au
                dwe,dwn,dwu=(me-projection*ae-damping*we)/mass.inertia_kg_m2,(mn-projection*an-damping*wn)/mass.inertia_kg_m2,(mu-projection*au-damping*wu)/mass.inertia_kg_m2
        rail_acceleration=ax*self.rail[0]+ay*self.rail[1]+az*self.rail[2]
        if on_rail:
            e,north,up=self.rail;along=ax*e+ay*north+az*up;velocity=vx*e+vy*north+vz*up
            if x*e+n*north+z*up<=0 and velocity<=0 and along<=0:vx=vy=vz=ax=ay=az=0.
            else:vx,vy,vz=velocity*e,velocity*north,velocity*up;ax,ay,az=along*e,along*north,along*up
        derivative=(vx,vy,vz,ax,ay,az,dae,dan,dau,dwe,dwn,dwu)
        if not details:return derivative
        return dict(air=air,speed=speed,q=q,mach=mach,reynolds=reynolds,coefficients=coeff,mass=mass,
            thrust=thrust,pressure=pressure,remaining=remaining,cda=chute,alpha=alpha,axis=(ae,an,au),
            omega=(we,wn,wu),derivative=derivative,drag_vertical=fu,natural_frequency=natural,
            damping_ratio=rotation.damping_ratio,rotation=rotation,rail_acceleration=rail_acceleration)
