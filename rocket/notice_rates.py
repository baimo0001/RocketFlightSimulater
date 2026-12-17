"""Count observed model-choice notices, independent of range and safety flags."""
from bisect import bisect_right
from math import isfinite

BREAKS = (12,15,20,25,30,40)
BANDS = ('<12°','12–<15°','15–<20°','20–<25°','25–<30°','30–<40°','≥40°','角度未取得')
CHANNELS = {
    'profile_height':'模式 · 最高点',
    'profile_position':'模式 · 二维位置',
    'damping_height':'阻尼 · 最高点',
    'damping_position':'阻尼 · 二维位置',
    'any':'任一提示',
}


def band(angle):
    if angle is None or not isfinite(angle) or not 0. <= angle <= 180.:
        return BANDS[-1]
    return BANDS[bisect_right(BREAKS,angle)]


def flags(pairs):
    result={}
    for key in ('profile','damping'):
        entry=pairs.get(key) or {}
        for metric in ('height','position'):
            flag=entry.get(metric+'_warning')
            result[key+'_'+metric]=flag if isinstance(flag,bool) else None
    # A positive comparison is informative even when the other one failed.
    result['any']=True if any(result.values()) else None if None in result.values() else False
    return result


def by_angle(cases):
    """Each case is (exit angle, paired results). Retain unavailable denominators."""
    groups={key:[] for key in ('全部',)+BANDS}
    for angle,pairs in cases:
        record=flags(pairs)
        groups['全部'].append(record)
        groups[band(angle)].append(record)
    result=[]
    for label,rows in groups.items():
        if not rows and label!='全部':
            continue
        entry={'band':label,'n':len(rows)}
        for key in CHANNELS:
            hits=sum(r[key] is True for r in rows)
            count=sum(r[key] is not None for r in rows)
            entry[key]=dict(hits=hits,assessed=count,unassessed=len(rows)-count,
                            rate=hits/count if count else None)
        result.append(entry)
    return result


def from_landings(landings):
    def pairs(row):
        risk=(row.get('assessment') or {}).get('risk') or {}
        return (risk.get('pairs') or {}) if risk.get('kind')=='model_sensitivity' else {}
    return by_angle((r.get('rail_exit_alpha_deg'),pairs(r)) for r in landings)


def display(data):
    if not data['assessed']:
        return '未评估'
    return f"{data['hits']}/{data['assessed']} ({data['rate']:.1%})"


def table_rows(rates):
    for row in rates:
        yield (row['band'],row['n'],*(display(row[k]) for k in CHANNELS))


def csv_rows(rates):
    yield ('exit_angle_band','numerical_count','comparison','notices','assessed','unassessed','notice_rate')
    for row in rates:
        for key in CHANNELS:
            v=row[key]
            yield (row['band'],row['n'],key,v['hits'],v['assessed'],v['unassessed'],v['rate'])
