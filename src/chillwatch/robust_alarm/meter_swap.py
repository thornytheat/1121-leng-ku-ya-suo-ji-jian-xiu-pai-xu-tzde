"""换表偏差核验。

新装仪表的读数不能直接套用旧表历史。维修班组会在换表前后用同一工况做交叠
点检，凭这组交叠读数估计新旧表之间的固定偏差：

* 交叠点足够、同一工况、且偏差离散度在仪表分辨率的容许范围内时，认定
  ``BIAS_VERIFIED``，在线读数按偏差修正后继续进入持续告警判定；
* 交叠不足、工况不一致或离散过大时，认定 ``BIAS_UNVERIFIED``，
  换表通道的读数只进人工复核；
* ``as_of`` 之后才补录的校准记录一律封存为 ``LATE_CALIBRATION_SEALED``，
  不得改写已经交班的告警，只在账本里留下“若当时已知”的对照。

物理换表（``meter_changes``）和校准记录（``calibrations``）分开：换表是现场
已发生的事实，校准则需要交叠读数才能证实偏差。所有通道都使用
``chillwatch.scales`` 的同一把量尺：压力 kPa、振动 mm/s。
"""
from __future__ import annotations

from collections import defaultdict
from math import isfinite
from statistics import median

from ..scales import PRESSURE_FLOOR, VIBRATION_FLOOR

CHANNELS = ('pressure', 'vibration')
STATUS_SWAP = 'BIAS_VERIFIED'
STATUS_REVIEW = 'BIAS_UNVERIFIED'
SEALED = 'LATE_CALIBRATION_SEALED'

MIN_OVERLAP = 3
SPREAD_MULTIPLE = 2.0


def channel_floor(channel: str) -> float:
    if channel == 'pressure':
        return PRESSURE_FLOOR
    if channel == 'vibration':
        return VIBRATION_FLOOR
    raise ValueError('CHANNEL_UNKNOWN')


def _finite(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError('INVALID_OVERLAP_READING')
    return float(value)


def _integer(record, key, code='INVALID_CALIBRATION_RECORD'):
    value = record.get(key)
    if type(value) is not int:
        raise ValueError(code)
    return value


def _identity(record):
    return (record.get('old_meter'), record.get('new_meter'))


def _groups(record):
    """按工况分组交叠点检，化霜点不算可比工况。"""
    buckets = defaultdict(list)
    for pair in record.get('overlap') or ():
        if not isinstance(pair, dict) or pair.get('defrost'):
            continue
        old = _finite(pair.get('old'))
        new = _finite(pair.get('new'))
        condition = (pair.get('duty'), pair.get('condition'))
        buckets[condition].append((pair, old, new, new - old))
    return buckets


def _summarise(pairs, floor):
    deltas = [pair[3] for pair in pairs]
    center = median(deltas)
    spread = max(floor, 1.4826 * median([abs(delta - center) for delta in deltas]))
    return center, spread


def assess(record, *, min_overlap: int = MIN_OVERLAP):
    """评估单份校准记录的偏差结论，不涉及时效。

    偏差只认“同一工况”的交叠读数：某一工况单独凑够点且离散够小，就能证实
    该工况下的固定偏差；多个工况各自成立但给不出同一个偏差时，判为待核。
    """
    channel = record.get('channel')
    if channel not in CHANNELS:
        raise ValueError('INVALID_CALIBRATION_CHANNEL')
    buckets = _groups(record)
    empty = {
        'status': STATUS_REVIEW, 'reason': 'NO_OVERLAP_READINGS',
        'offset': None, 'offset_hint': None, 'uncertainty': None,
        'overlap_points': 0, 'excluded_points': 0, 'total_points': 0,
        'condition': None, 'samples': [],
    }
    if not buckets:
        return empty
    floor = channel_floor(channel)
    total = sum(len(group) for group in buckets.values())
    qualifying = {}
    for condition, pairs in buckets.items():
        center, spread = _summarise(pairs, floor)
        if len(pairs) >= min_overlap and spread <= SPREAD_MULTIPLE * floor:
            qualifying[condition] = (pairs, center, spread)

    if len(qualifying) == 1:
        (condition, (pairs, center, spread)), = qualifying.items()
        status, reason = STATUS_SWAP, STATUS_SWAP
    elif len(qualifying) > 1:
        centers = [center for _, center, _ in qualifying.values()]
        if max(centers) - min(centers) <= SPREAD_MULTIPLE * floor:
            # 多个工况给出同一个偏差，也能证实。
            condition, (pairs, center, spread) = min(
                qualifying.items(), key=lambda item: (-len(item[1][0]), repr(item[0]))
            )
            status, reason = STATUS_SWAP, STATUS_SWAP
        else:
            condition, (pairs, center, spread) = min(
                qualifying.items(), key=lambda item: (-len(item[1][0]), repr(item[0]))
            )
            status, reason = STATUS_REVIEW, 'MIXED_OPERATING_CONDITION'
    else:
        condition, pairs = min(buckets.items(), key=lambda item: (-len(item[1]), repr(item[0])))
        center, spread = _summarise(pairs, floor)
        if len(buckets) > 1:
            # 交叠读数散在多个工况且没有一个工况能单独证实偏差。
            status, reason = STATUS_REVIEW, 'MIXED_OPERATING_CONDITION'
        elif len(pairs) < min_overlap:
            status, reason = STATUS_REVIEW, 'INSUFFICIENT_OVERLAP'
        else:
            status, reason = STATUS_REVIEW, 'INCONSISTENT_OVERLAP'

    excluded = total - len(pairs)
    samples = [
        {
            'minute': raw.get('minute'),
            'duty': raw.get('duty'),
            'condition': raw.get('condition'),
            'old': old,
            'new': new,
            'delta': delta,
        }
        for raw, old, new, delta in pairs
    ]
    return {
        'status': status, 'reason': reason,
        'offset': center if status == STATUS_SWAP else None,
        'offset_hint': center,
        'uncertainty': spread,
        'overlap_points': len(pairs), 'excluded_points': excluded,
        'total_points': total,
        'condition': condition, 'samples': samples,
    }


def _parse_changes(changes):
    by_channel = {}
    for record in changes or ():
        if not isinstance(record, dict):
            raise ValueError('INVALID_METER_CHANGE')
        unit = record.get('unit')
        channel = record.get('channel')
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError('INVALID_METER_CHANGE')
        if channel not in CHANNELS:
            raise ValueError('INVALID_CALIBRATION_CHANNEL')
        at = _integer(record, 'at', 'INVALID_METER_CHANGE')
        old_meter = record.get('old_meter')
        new_meter = record.get('new_meter')
        if not isinstance(old_meter, str) or not isinstance(new_meter, str):
            raise ValueError('INVALID_METER_CHANGE')
        key = (unit, channel)
        current = by_channel.get(key)
        if current is not None and current['at'] == at and (
            current['old_meter'], current['new_meter']
        ) != (old_meter, new_meter):
            raise ValueError('AMBIGUOUS_METER_CHANGE')
        if current is None or at >= current['at']:
            by_channel[key] = {
                'unit': unit, 'channel': channel, 'at': at,
                'old_meter': old_meter, 'new_meter': new_meter,
            }
    return by_channel


def _parse_calibrations(calibrations):
    grouped = defaultdict(list)
    for record in calibrations or ():
        if not isinstance(record, dict):
            raise ValueError('INVALID_CALIBRATION_RECORD')
        unit = record.get('unit')
        channel = record.get('channel')
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError('INVALID_CALIBRATION_RECORD')
        if channel not in CHANNELS:
            raise ValueError('INVALID_CALIBRATION_CHANNEL')
        _integer(record, 'recorded')
        grouped[unit, channel].append(record)
    return grouped


def _verdict(change, record, assessment):
    return {
        'unit': change['unit'], 'channel': change['channel'],
        **assessment,
        'effective_minute': change['at'],
        'old_meter': change['old_meter'], 'new_meter': change['new_meter'],
        'recorded': record.get('recorded'),
        'revision': record.get('revision'),
    }


def _unverified(change, reason):
    return {
        'unit': change['unit'], 'channel': change['channel'],
        'status': STATUS_REVIEW, 'reason': reason,
        'offset': None, 'offset_hint': None, 'uncertainty': None, 'overlap_points': 0,
        'excluded_points': 0, 'total_points': 0,
        'condition': None, 'samples': [],
        'effective_minute': change['at'],
        'old_meter': change['old_meter'], 'new_meter': change['new_meter'],
        'recorded': None, 'revision': None,
    }


def _sealed_entry(record, change, adopted, min_overlap):
    assessment = assess(record, min_overlap=min_overlap)
    changed = assessment['status'] != adopted['status']
    if (
        assessment['offset'] is not None and adopted['offset'] is not None
        and round(assessment['offset'], 6) != round(adopted['offset'], 6)
    ):
        changed = True
    return {
        'recorded': record.get('recorded'),
        'revision': record.get('revision'),
        'reason': SEALED,
        'would_have_status': assessment['status'],
        'would_have_offset': assessment['offset'],
        'overlap_points': assessment['overlap_points'],
        'matches_installed_meters': _identity(record) == (change['old_meter'], change['new_meter']),
        'would_change_verdict': changed,
    }


def resolve_swaps(changes, calibrations, *, as_of=None, min_overlap: int = MIN_OVERLAP):
    """结合物理换表与校准记录，返回 ``{unit: {channel: 结论}}``。

    ``as_of`` 之后才记录的校准不参与结论，统一封存在 ``sealed`` 里。
    """
    if type(min_overlap) is not int or min_overlap < 1:
        raise ValueError('INVALID_OVERLAP_THRESHOLD')
    installed = _parse_changes(changes)
    logs = _parse_calibrations(calibrations)
    resolutions = defaultdict(dict)
    for (unit, channel), change in sorted(installed.items()):
        available = [
            record for record in logs.get((unit, channel), ())
            if as_of is None or record['recorded'] <= as_of
        ]
        late = [
            record for record in logs.get((unit, channel), ())
            if as_of is not None and record['recorded'] > as_of
        ]
        matching = [record for record in available if _identity(record) == (change['old_meter'], change['new_meter'])]
        ignored = [
            {
                'recorded': record.get('recorded'),
                'revision': record.get('revision'),
                'reason': 'METER_IDENTITY_MISMATCH',
            }
            for record in available
            if _identity(record) != (change['old_meter'], change['new_meter'])
        ]
        if not available:
            verdict = _unverified(change, 'NO_CALIBRATION_AT_HANDOFF')
        elif not matching:
            verdict = _unverified(change, 'METER_IDENTITY_MISMATCH')
        else:
            governing = max(matching, key=lambda item: (item['recorded'], item.get('revision', 0)))
            assessment = assess(governing, min_overlap=min_overlap)
            verdict = _verdict(change, governing, assessment)
        verdict.setdefault('sealed', [])
        verdict['sealed'] = [
            _sealed_entry(record, change, verdict, min_overlap)
            for record in sorted(late, key=lambda item: (item['recorded'], item.get('revision', 0)))
        ]
        verdict['ignored'] = ignored
        resolutions[unit][channel] = verdict
    return {unit: dict(channels) for unit, channels in sorted(resolutions.items())}


def active_for(resolution, minute):
    return minute >= resolution['effective_minute']


def evidence_rows(resolutions):
    """供页面和导出的换表核验汇总。"""
    rows = []
    for unit, channels in sorted(resolutions.items()):
        for channel in CHANNELS:
            item = channels.get(channel)
            if item is None:
                continue
            rows.append({
                'unit': unit,
                'channel': channel,
                'status': item['status'],
                'reason': item['reason'],
                'offset': item['offset'],
                'offset_hint': item.get('offset_hint'),
                'uncertainty': item['uncertainty'],
                'overlap_points': item['overlap_points'],
                'excluded_points': item.get('excluded_points', 0),
                'effective_minute': item['effective_minute'],
                'old_meter': item['old_meter'],
                'new_meter': item['new_meter'],
                'condition': ' | '.join(str(part) for part in item['condition']) if item['condition'] else None,
                'sealed_records': len(item['sealed']),
                'ignored_records': len(item.get('ignored') or ()),
            })
    return rows


def ledger_rows(resolutions):
    """迟到校准和身份不符记录的封存明细。"""
    rows = []
    for unit, channels in sorted(resolutions.items()):
        for channel in CHANNELS:
            item = channels.get(channel)
            if item is None:
                continue
            for entry in item['sealed']:
                rows.append({
                    'unit': unit, 'channel': channel, 'kind': 'SEALED',
                    'recorded': entry['recorded'], 'revision': entry['revision'],
                    'reason': entry['reason'],
                    'would_have_status': entry['would_have_status'],
                    'would_have_offset': entry['would_have_offset'],
                    'matches_installed_meters': entry['matches_installed_meters'],
                    'would_change_verdict': entry['would_change_verdict'],
                })
            for entry in item.get('ignored') or ():
                rows.append({
                    'unit': unit, 'channel': channel, 'kind': 'IGNORED',
                    'recorded': entry['recorded'], 'revision': entry['revision'],
                    'reason': entry['reason'],
                })
    return rows


def sample_rows(resolutions):
    """可复查的点检样例：每个交叠点保留旧表、新表、偏差和采用的结论。"""
    rows = []
    for unit, channels in sorted(resolutions.items()):
        for channel in CHANNELS:
            item = channels.get(channel)
            if item is None:
                continue
            for sample in item['samples']:
                rows.append({
                    'unit': unit,
                    'channel': channel,
                    'minute': sample['minute'],
                    'duty': sample['duty'],
                    'condition': sample['condition'],
                    'old': sample['old'],
                    'new': sample['new'],
                    'delta': sample['delta'],
                    'status': item['status'],
                    'adopted_offset': item['offset'],
                })
    return rows


def counterfactual(naive, adopted):
    """同条件的反事实：不做偏差修正时会触发哪些读数。"""
    unit_set = sorted({point['unit'] for point in naive} | {point['unit'] for point in adopted})
    naive_by_unit = defaultdict(list)
    adopted_by_unit = defaultdict(list)
    for point in naive:
        naive_by_unit[point['unit']].append(point)
    for point in adopted:
        adopted_by_unit[point['unit']].append(point)
    rows = []
    for unit in unit_set:
        naive_minutes = sorted(p['minute'] for p in naive_by_unit[unit] if p['alarm'])
        adopted_alarm = sorted(p['minute'] for p in adopted_by_unit[unit] if p['alarm'])
        review_minutes = sorted(p['minute'] for p in adopted_by_unit[unit] if p.get('review'))
        rows.append({
            'unit': unit,
            'naive_alarm_minutes': naive_minutes,
            'adopted_alarm_minutes': adopted_alarm,
            'review_minutes': review_minutes,
            'false_alarm_minutes_avoided': sorted(set(naive_minutes) - set(adopted_alarm) - set(review_minutes)),
        })
    return rows
