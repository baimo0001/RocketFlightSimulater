"""CSV ingestion with explicit columns, units, provenance and time validation."""
import csv
import hashlib
import io
import math
from pathlib import Path

from .project import ProjectError


def inspect_csv(path):
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 40_000_000:
            raise ProjectError('CSV 超过 40 MB，请先截取本次飞行记录')
        try:
            text = raw.decode('utf-8-sig')
            encoding = 'UTF-8'
        except UnicodeDecodeError:
            text = raw.decode('gb18030')
            encoding = 'GB18030'
        text = '\n'.join(line for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#'))
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        columns = [name.strip() for name in (reader.fieldnames or [])]
        if not columns or len(set(columns)) != len(columns):
            raise ProjectError('CSV 需要不重复的列名')
        reader.fieldnames = columns
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ProjectError(f'CSV 第 {reader.line_num} 行列数与表头不一致')
            rows.append(row)
            if len(rows) > 200000:
                raise ProjectError('记录超过 200000 行，请先截取本次飞行')
        if len(rows) < 3:
            raise ProjectError('CSV 至少需要 3 个数据点')
        return {'columns': columns, 'rows': rows, 'source_name': Path(path).name,
                'source_sha256': hashlib.sha256(raw).hexdigest(), 'encoding': encoding}
    except (OSError, UnicodeError, csv.Error) as exc:
        raise ProjectError(f'CSV 无法读取：{exc}') from exc


def _key(value):
    return value.casefold().replace(' ', '').replace('（', '(').replace('）', ')')


def choose_column(columns, requested, aliases, label):
    if requested:
        if requested not in columns:
            raise ProjectError(f'{label}列不存在：{requested}')
        return requested
    found = [name for name in columns if _key(name) in aliases]
    if len(found) != 1:
        raise ProjectError(f'请指定{label}列；当前列：' + ', '.join(columns))
    return found[0]


TIME_ALIASES = {'time_s', 'time_ms', 'elapsed_ms', 'elapsed_s', 'time', 't', '时间',
                '时间(s)', '时间(ms)', 'time(s)', 'time(ms)', 'timestamp_s'}
HEIGHT_ALIASES = {'altitude_m', 'height_m', 'altitude', 'height', 'height_ft', 'altitude_ft',
                  '高度', '高度(m)', '海拔(m)', '气压高度(m)', 'altitude(m)', 'height(m)',
                  '高度(ft)', 'altitude(ft)', 'height(ft)', 'height_cm', '高度(cm)'}


def read_altimeter(path, time_column=None, altitude_column=None, time_unit='auto', altitude_unit='auto'):
    data = inspect_csv(path)
    tc = choose_column(data['columns'], time_column, TIME_ALIASES, '时间')
    hc = choose_column(data['columns'], altitude_column, HEIGHT_ALIASES, '高度')
    if tc == hc:
        raise ProjectError('时间与高度必须选择不同的列')
    if time_unit == 'auto':
        time_unit = 'ms' if 'ms' in _key(tc) else 's'
    if altitude_unit == 'auto':
        altitude_unit = 'ft' if 'ft' in _key(hc) else 'cm' if 'cm' in _key(hc) else 'm'
    if time_unit not in ('s', 'ms') or altitude_unit not in ('m', 'ft', 'cm'):
        raise ProjectError('时间单位支持 s/ms，高度单位支持 m/ft/cm')
    tf, hf = {'s': 1., 'ms': .001}[time_unit], {'m': 1., 'ft': .3048, 'cm': .01}[altitude_unit]
    samples = []
    for number, row in enumerate(data['rows'], 2):
        try:
            t, h = float(row[tc])*tf, float(row[hc])*hf
        except (TypeError, ValueError) as exc:
            raise ProjectError(f'第 {number} 行时间或高度不是数值') from exc
        if not math.isfinite(t) or not math.isfinite(h):
            raise ProjectError(f'第 {number} 行含 NaN 或无穷值')
        if samples and t <= samples[-1]['time_s']:
            raise ProjectError(f'第 {number} 行时间重复或倒退，请选择单次连续记录')
        samples.append({'time_s': t, 'altitude_m': h})
    return {key: data[key] for key in ('source_name', 'source_sha256', 'encoding')} | {
        'time_column': tc, 'altitude_column': hc, 'time_unit': time_unit,
        'altitude_unit': altitude_unit, 'samples': samples}


def align_altimeter(record, launch_time_s=None, altitude_offset_m=None, filter_window=5):
    from statistics import median
    from scipy.ndimage import median_filter

    samples = record['samples']
    if isinstance(filter_window, bool) or filter_window != int(filter_window) or not 1 <= filter_window <= 51 or filter_window % 2 != 1:
        raise ProjectError('中值滤波窗口须为 1～51 的奇数，1 表示不滤波')
    heights = median_filter([row['altitude_m'] for row in samples], size=filter_window, mode='nearest').tolist()
    initial = heights[:min(10, max(3, len(samples)//20))]
    ground = median(initial)
    noise = 1.4826*median(abs(value-ground) for value in initial)
    threshold = max(2., 6*noise)
    crossing = next((i for i in range(len(samples)-2)
                     if all(heights[j] > ground+threshold for j in range(i,i+3))), None)
    if crossing is None:
        raise ProjectError('未识别到持续上升，请检查高度列、单位和记录范围')
    ground_band = max(.25, 3*noise)
    onset = max((i for i in range(crossing+1) if heights[i] <= ground+ground_band), default=0)
    detected_launch = samples[onset]['time_s']
    launch = detected_launch if launch_time_s is None else float(launch_time_s)
    prelaunch = [height for row,height in zip(samples,heights) if row['time_s'] <= launch]
    offset = (median(prelaunch) if prelaunch else ground) if altitude_offset_m is None else float(altitude_offset_m)
    if not math.isfinite(launch) or not math.isfinite(offset):
        raise ProjectError('点火时间和高度基准必须为有限数值')
    aligned = [{'time_s': row['time_s']-launch, 'altitude_m': height-offset,
                'raw_altitude_m': row['altitude_m']-offset} for row,height in zip(samples,heights)]
    flight = [row for row in aligned if row['time_s'] >= 0]
    if len(flight) < 5:
        raise ProjectError('点火后至少需要 5 个高度数据点')
    peak_index = max(range(len(flight)), key=lambda i: flight[i]['altitude_m'])
    height = flight[peak_index]['altitude_m']
    if (height <= 1 or peak_index == 0 or peak_index == len(flight)-1
            or height-min(row['altitude_m'] for row in flight[peak_index+1:]) < max(1., .01*height)):
        raise ProjectError('记录必须包含上升、最高点及一段下降；不能以末点或截断曲线标定最高点')
    return {**record, 'samples': aligned, 'launch_time_s': launch, 'altitude_offset_m': offset,
            'detected_launch_time_s': detected_launch, 'filter_window': filter_window,
            'alignment_note': '起飞检测采用持续上升与地面噪声阈值，时间估计可手动覆盖；不按最高点移动曲线。',
            'measured_apogee_m': height, 'measured_apogee_time_s': flight[peak_index]['time_s']}
