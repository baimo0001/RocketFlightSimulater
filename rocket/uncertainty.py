"""Sensor noise, local peak inference and multi-input inverse response sampling."""
import math
import numpy as np

from .project import ProjectError


def estimate_noise(times, heights, resolution_m=0.):
    t,h=np.asarray(times,float),np.asarray(heights,float)
    if (not math.isfinite(resolution_m) or resolution_m<0 or len(t)!=len(h)
            or not np.isfinite(t).all() or not np.isfinite(h).all() or np.any(np.diff(t)<=0)):
        raise ProjectError('高度计时间、分辨率或读数无效')
    def robust(x):
        if len(x)<3:return 0.
        return float(1.4826*np.median(abs(x-np.median(x))))
    pre=robust(h[t<0])
    # White noise at equal cadence. Avoid treating logging gaps as noise.
    f=t>=0
    dt=np.diff(t[f])
    d2=np.diff(h[f],n=2)
    equal=np.isclose(dt[1:],dt[:-1],rtol=.01,atol=1.e-8)
    moving=robust(d2[equal])/math.sqrt(6)
    floor=resolution_m/math.sqrt(12)
    sigma=max(pre,moving,floor)
    if not np.isfinite(sigma) or sigma<=8*np.finfo(float).eps*max(1.,float(np.max(abs(h)))):
        raise ProjectError('σ_k 不可用，高度噪声为零或缺少有效样本，请提供仪器分辨率')
    return dict(preflight_m=pre,second_difference_m=moving,resolution_floor_m=floor,sigma_m=sigma)


def local_apogee(times, heights, center, sigma, rng, draws):
    """Fit a vertex and resample both the height and location of that vertex."""
    t,h=np.asarray(times,float),np.asarray(heights,float)
    span=max(.5,4.*float(np.median(np.diff(t))))
    # Short median filters can select a single noise excursion on a broad top.
    # A coarse local mean supplies a stable starting location only.
    from scipy.ndimage import median_filter, uniform_filter1d
    width=max(1,round(span/float(np.median(np.diff(t)))))
    nearby=np.flatnonzero((abs(t-center)<2*span)&(t>=0))
    coarse=uniform_filter1d(median_filter(h,size=3),size=width)
    if not len(nearby):raise ProjectError('最高点附近没有有效记录')
    initial=center=t[nearby[coarse[nearby].argmax()]]
    for _ in range(8):
        mask=(abs(t-center)<=span+1e-10)&(t>=0)
        x=t[mask]-center
        y=h[mask]
        if len(x)<5 or x.min()>=0 or x.max()<=0:
            raise ProjectError('峰值附近缺少两侧高度数据，无法估计最高点')
        # Exclude isolated telemetry spikes before least squares.
        smooth=median_filter(y,size=3,mode='nearest')
        keep=abs(y-smooth)<=max(7*sigma,1.)
        design=np.column_stack([np.ones_like(x),x,x*x])
        for _ in range(2):
            if keep.sum()<5:raise ProjectError('最高点拟合有效样本不足')
            pinv=np.linalg.pinv(design[keep])
            a,b,c=pinv@y[keep]
            residual=y-design@np.array([a,b,c])
            good=abs(residual-np.median(residual))<=max(6*sigma,6*np.median(abs(residual)),1e-6)
            if np.array_equal(good,keep):break
            keep=good
        if c>=-1e-9:
            if span<1.:
                span*=1.5
                continue
            raise ProjectError('最高点附近曲率不足，无法估计峰值不确定度')
        vertex=float(np.clip(-b/(2*c),x.min(),x.max()))
        if abs(vertex)>.75*span and span<1.:
            span*=1.5
            continue
        at=center+vertex
        if abs(vertex)<span*.05:break
        if abs(center+vertex-initial)>span*.75:
            center=initial
            span*=1.5
            continue
        center=at
    if c>=-1.e-9 or not x.min()<vertex<x.max():
        raise ProjectError('峰值不在拟合窗口内部')
    height=float(a+b*vertex+c*vertex**2)
    changes=rng.standard_normal((draws,pinv.shape[1]))@pinv.T*sigma
    aa,bb,cc=changes.T+np.array([a,b,c])[:,None]
    pos=np.where(cc<0,np.clip(-bb/(2*np.minimum(cc,-1e-12)),x.min(),x.max()),
                 np.where(bb+cc*(x.min()+x.max())>0,x.max(),x.min()))
    fixed=changes@np.array([1.,vertex,vertex*vertex])
    peak=aa+bb*pos+cc*pos**2-height-fixed
    return at,height,fixed,peak


def peak_bias(t, heights, exact_height, exact_time, sigma):
    """Remove deterministic bias of a quadratic fit to a non-quadratic peak.

    The observed and noiseless forward records must have the same cadence.
    """
    _,z,_,_=local_apogee(t,heights,exact_time,sigma,np.random.default_rng(0),0)
    return float(z-exact_height)


def summarize_draws(k, components):
    values=np.sum(list(components.values()),axis=0)
    std=float(np.std(values,ddof=1))
    noise=float(np.std(components['measurement']+components['apogee'],ddof=1))
    if not 0<noise or not 0<std or not np.isfinite(values).all():
        raise ProjectError('σ_k 不可用，逆解的传播不确定度为零或非有限值')
    # Basic bootstrap uses quantiles of estimation error, in reverse order.
    return dict(k_std=std,k_std_noise_only=noise,k_ci95=(k-np.quantile(values,[.975,.025])).tolist(),
                k_std_components={key:float(np.std(v,ddof=1)) for key,v in components.items()})


def inverse_uncertainty(k, simulate, lo, hi, sigma, noise, weights, rng, draws,
                        parameters, window, baseline_uncertainty=0.):
    """Local second-order response surface. One physical factor at a time,
    combined by joint MC draws. Cross terms between different factors are omitted.
    """
    from scipy.ndimage import median_filter
    from .dispersion import draw_parameter
    nominal=simulate(k,{})
    slope=(simulate(hi,{})-simulate(lo,{}))/(hi-lo)
    denominator=float(np.dot(weights*slope,slope))
    if not denominator>1e-18:raise ProjectError('σ_k 不可用，残差对 k 不敏感')
    project=weights*slope/denominator
    if len(project)==1:
        measurement,apogee=(delta*project[0] for delta in noise)
    else:
        # Redraw raw heights before applying the same median filter.
        measurement=np.empty(draws)
        size=max(1,min(128,1000000//len(nominal)))
        baseline=median_filter(nominal,size=window,mode='nearest')
        for i in range(0,draws,size):
            z=rng.normal(0.,sigma,(min(draws-i,size),len(nominal)))
            filtered=median_filter(nominal+z,size=(1,window),mode='nearest')
            measurement[i:i+len(z)]=(filtered-baseline)@project
        apogee=np.zeros(draws)
    measurement+=rng.normal(0.,baseline_uncertainty,draws)*project.sum()
    parts=dict(measurement=measurement,apogee=apogee)
    for param in parameters:
        key,sd=param['name'],param['sigma']
        parts[key]=np.zeros(draws)
        mean=0. if key=='cg_shift_m' else 1.
        if not sd and param['mean']==mean:continue
        scale=max(sd,abs(param['mean']-mean))
        shift=min(scale,.49) if mean else scale
        plus=float((simulate(k,{key:mean+shift})-nominal)@project)
        minus=float((simulate(k,{key:mean-shift})-nominal)@project)
        z=(draw_parameter(param,rng,draws)-mean)/shift
        parts[key]=-.5*((plus-minus)*z+(plus+minus)*z*z)
    return summarize_draws(k,parts)
