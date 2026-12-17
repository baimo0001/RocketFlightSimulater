"""Run independent statistical checks, with fixed seeds and no tuning."""
import json
import numpy as np
from rocket.dispersion_stats import prediction_ellipse,ellipse_coverage
from rocket.uncertainty import estimate_noise,local_apogee,summarize_draws

SEED=20261213


def ellipse_trials(repetitions=4096):
    rng=np.random.default_rng(SEED)
    methods={key:[] for key in ('loo','gaussian','split')}
    for _ in range(repetitions):
        x=rng.normal(size=(48,2))
        test=rng.normal(size=(512,2))
        for key,rows in methods.items():
            region=prediction_ellipse(x,key)
            rows.append(ellipse_coverage(region,test))
    return {key:dict(coverage=float(np.mean(values)),se=float(np.std(values,ddof=1)/np.sqrt(repetitions)),
                     repetitions=repetitions,fit_n=48,test_n=512,
                     accepted=bool(.945<=np.mean(values)<=.955)) for key,values in methods.items()}


def noise_trials(repetitions=500,physical=True,*,seed=SEED):
    """Sensor-only check. Hold other inputs known and invert the same local
    H(k) response for every replicate. Use a reference trajectory from project A
    with 100 Hz observations, plus an ideal parabolic control. The fixed response
    grid avoids 2,000 identical forward solves. All intervals use 2,048 draws.
    """
    from scipy.ndimage import median_filter
    from .error_warning_fit import wilson
    rng=np.random.default_rng(seed)
    sampler=np.random.default_rng(seed+1)
    t=np.arange(-2000,2001)*.01
    height=np.where(t<0,0.,500.-5.*(t-10.)**2)
    truth,slope=1.3,-50.
    if physical:
        from pathlib import Path
        from rocket.project import load_project
        from rocket.motor import build_motor
        from rocket.kernel import integrate_flight
        from scipy.interpolate import PchipInterpolator
        p=load_project(Path(__file__).resolve().parents[1]/'examples/end_to_end/project_A.json')
        motor=build_motor(p)
        def simulate(k,times=None):
            p['body']['drag_scale']=float(k)
            return integrate_flight(p,motor,retain_samples=False,ascent_only=times is None,observation_times=times)
        nominal=simulate(truth)
        t=np.arange(-2000,int(100*(nominal['summary']['apogee_time_s']+2)))*.01
        height=np.array(simulate(truth,t)['observed_heights_m'])
        knots=truth+np.linspace(-.08,.08,9)
        heights=[simulate(k)['summary']['apogee_m'] for k in knots]
        inverse=PchipInterpolator(heights[::-1],knots[::-1],extrapolate=False)
    rows=[]
    for sigma in (.02,.08,.3,1.):
        from rocket.uncertainty import peak_bias
        bias0=peak_bias(t,height,nominal['summary']['apogee_m'],
                        nominal['summary']['apogee_time_s'],sigma) if physical else 0.
        estimated=[]
        hits=0
        for _ in range(repetitions):
            y=height+rng.normal(0.,sigma,len(height))
            noise=estimate_noise(t,y)['sigma_m']
            estimated.append(noise)
            center=t[median_filter(y,size=5).argmax()]
            _,z,measurement,peak=local_apogee(t,y,center,noise,sampler,2048)
            estimate=truth+(z-500.)/slope
            if physical:
                estimate=inverse(z-bias0)
                slope=1/inverse.derivative()(z-bias0)
            result=summarize_draws(estimate,dict(measurement=measurement/slope,apogee=peak/slope))
            a,b=result['k_ci95']
            hits+=int(a<=truth<=b)
        bias=float(np.mean(estimated)/sigma-1)
        rows.append(dict(sigma_m=sigma,projection_bias_m=bias0,mean_estimate_m=float(np.mean(estimated)),relative_bias=bias,
                         hits=hits,trials=repetitions,coverage=hits/repetitions,wilson95=wilson(hits,repetitions),
                         accepted=abs(bias)<.2 and .93<=hits/repetitions<=.97))
    return rows


if __name__=='__main__':
    print(json.dumps(dict(seed=SEED,noise=noise_trials(),parabolic_control=noise_trials(physical=False),
                          ellipse=ellipse_trials()),indent=2))
