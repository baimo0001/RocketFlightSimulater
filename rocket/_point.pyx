"""Optional scalar acceleration for B, constant wind and constant Cd.

Only the repeated arithmetic in the right hand side and diagnostic node
sampling is specialized. Keep the project mass, motor, recovery, angular
laws and SciPy tolerances unchanged. No fast-math or unchecked array access.
"""
from libc.math cimport sqrt, atan2, fabs, pow, exp, copysign

cdef class Point:
    cdef object d, angular, dry, coefficients, recovery, deployments, components
    cdef double finish, cd, scale, area, altitude, rho0, temperature, pressure, east, north
    cdef double nozzle, damp, jet, tf, diameter, multiplier
    cdef bint ref, compat, variable
    def __init__(self,d):
        self.d=d
        self.finish=d.motor.duration
        self.dry=d.mass.at(self.finish+1.)
        self.angular=d.angular
        self.cd=d.aero.constant
        self.coefficients=d.aero.coeffs(0.,0.,0.)
        self.components=d.aero.components
        self.scale=d.scale
        self.area=d.area
        self.altitude=d.p['launch']['altitude_m']
        air=d.models.atmosphere
        self.rho0=air.density_factor
        self.temperature=air.temperature_k+air.temperature_offset_k
        self.pressure=air.sea_level_pressure_pa
        self.variable=air.variable_gravity
        self.east=d.models.wind.east_m_s
        self.north=d.models.wind.north_m_s
        self.recovery=d.models.recovery
        self.deployments=d.deployments
        self.nozzle=d.p['motor']['nozzle_position_m'] if d.p['motor']['nozzle_position_m'] is not None else d.p['body']['length_m']
        self.damp=d.p['attitude']['pitch_damping_factor']
        self.jet=d.p['attitude']['jet_damping_factor']
        self.tf=d.tf
        self.diameter=d.p['body']['diameter_m']
        self.multiplier=d.multiplier
        self.ref=d.reference_damping
        self.compat=d.compatible

    def point(self,double t,const double[:] y,bint summary=False):
        cdef double vx=y[3],vy=y[4],vz=y[5],a=y[6],b=y[7],c=y[8],i=y[9],j=y[10],k=y[11]
        cdef double x=vx-self.east,n=vy-self.north,z=vz
        cdef double v=sqrt(x*x+n*n+z*z), norm=sqrt(a*a+b*b+c*c)
        cdef double alt=self.altitude+y[2]
        cdef double h=min(20000.,max(-500.,alt))
        cdef double temp=self.temperature-.0065*min(h,11000.)
        cdef double pressure=self.pressure*pow(temp/self.temperature,9.80665/(287.05287*.0065))
        cdef double density,gravity=9.80665
        if h>11000.:pressure*=exp(-9.80665*(h-11000.)/(287.05287*temp))
        density=pressure/(287.05287*temp)*self.rho0
        if self.variable:gravity*=pow(6371000./(6371000.+alt),2.)
        cdef double q=.5*density*v*v, mach=v/sqrt(1.4*287.05287*temp)
        cdef double thrust=0.,m,cg,inertia,flow,ax,ay,az
        if t>self.finish:
            mass=self.dry
        else:
            mass=self.d.mass.at(t)
            thrust=self.tf*self.d.motor.at(t)[0]
        m=mass.mass_kg
        cg=mass.cg_m
        inertia=mass.inertia_kg_m2
        flow=mass.mass_flow_kg_s
        if norm<=1.e-15:a,b,c=0.,0.,1.
        else:a,b,c=a/norm,b/norm,c/norm
        cdef double proj=i*a+j*b+k*c
        i,j,k=i-proj*a,j-proj*b,k-proj*c
        cdef double u=a*x+b*n+c*z
        cdef double px=x-u*a,py=n-u*b,pz=z-u*c
        cdef double lateral=sqrt(px*px+py*py+pz*pz)
        cdef double alpha=atan2(lateral,u) if v>1.e-12 else 0.
        cdef double chute=0.,factor,normal,axial,cn,pitch,drag,accel
        cdef double nx=b*pz-c*py,ny=c*px-a*pz,nz=a*py-b*px
        cdef double rate,cap,coefficient,torque,mx,my,mz,dx,dy,dz
        cdef double g,pos,damping=0.,total=0.,frequency=0.
        ratio=None
        if self.deployments:
            chute=self.recovery.cd_area_at(t,self.deployments)
            if not summary:
                factor=-.5*density*((0. if self.compat else self.scale*self.cd*self.area)+chute)*v
                return (vx,vy,vz,(thrust*a+factor*x)/m,(thrust*b+factor*n)/m,
                        (thrust*c+factor*z)/m-gravity,0.,0.,0.,0.,0.,0.)
        else:
            if self.compat:self.angular.mach=mach
            if not self.ref and v>1.e-9:
                for g,pos in self.components:total+=g*(pos-cg)**2
                damping=q*self.area/v*total*self.damp
            if not self.compat:damping+=self.jet*flow*(self.nozzle-cg)**2
            if summary:
                rot=self.angular.tangent(alpha,cg,q*self.area,inertia,damping)
                frequency=rot.natural_frequency_rad_s
                if not self.ref:ratio=rot.damping_ratio
            else:
                drag,cn,pitch=self.angular.load(alpha,self.cd,cg)
                normal=-q*self.area*cn/lateral if lateral>1.e-12 else 0.
                axial=q*self.area*self.scale*drag
                ax=(thrust*a+(-axial*a+normal*px))/m
                ay=(thrust*b+(-axial*b+normal*py))/m
                az=(thrust*c+(-axial*c+normal*pz))/m-gravity
                if self.ref and lateral>=.001:
                    rate=(nx*i+ny*j+nz*k)/lateral
                    cap=(pitch+cn*cg)/self.diameter
                    coefficient=copysign(min(max(cap,0.),self.multiplier*(rate/v)**2),rate)
                    pitch-=self.diameter*coefficient
                torque=q*self.area*pitch/lateral if lateral>1.e-12 else 0.
                mx,my,mz=torque*nx,torque*ny,torque*nz
                proj=mx*a+my*b+mz*c
                dx=(mx-proj*a-damping*i)/inertia
                dy=(my-proj*b-damping*j)/inertia
                dz=(mz-proj*c-damping*k)/inertia
                return vx,vy,vz,ax,ay,az,j*c-k*b,k*a-i*c,i*b-j*a,dx,dy,dz
        return dict(mass=mass,coefficients=self.coefficients,speed=v,alpha=alpha,q=q,mach=mach,
                    cda=chute,natural_frequency=frequency,damping_ratio=ratio)
