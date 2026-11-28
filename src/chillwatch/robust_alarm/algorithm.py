from __future__ import annotations

from .contracts import AlarmMeasure

from math import exp, hypot, isfinite

from ..scales import vibration_mm_s
from .meter_swap import STATUS_REVIEW, STATUS_SWAP, active_for

CHANNELS = ('pressure', 'vibration')
CHANNEL_LABELS = {'pressure': '排气压力', 'vibration': '轴承振动'}


def logistic(value):
    if value >= 0:
        return 1 / (1 + exp(-value))
    odds = exp(value)
    return odds / (1 + odds)


def channel_reading(point, channel):
    if channel == 'pressure':
        return point.pressure_kpa
    if channel == 'vibration':
        return vibration_mm_s(point.vibration, point.vibration_scale)
    raise ValueError('CHANNEL_UNKNOWN')


def resolve_channels(point, resolutions):
    """按换表核验结论给出每个通道的可用读数与证据。

    旧表读数沿用历史基线；偏差已核实的换表通道按偏移修正后再比基线；
    偏差未核实的换表通道不参与打分，只留下复核证据。
    """
    resolved = {}
    for channel in CHANNELS:
        verdict = (resolutions or {}).get(channel)
        value = channel_reading(point, channel)
        if verdict is None or not active_for(verdict, point.minute):
            resolved[channel] = {
                'value': value, 'basis': 'REFERENCE', 'verdict': None, 'review': False,
            }
            continue
        if verdict['status'] == STATUS_SWAP:
            resolved[channel] = {
                'value': value - verdict['offset'],
                'basis': 'SWAP_BIAS',
                'offset': verdict['offset'],
                'verdict': verdict,
                'review': False,
            }
        else:
            resolved[channel] = {
                'value': None,
                'basis': 'SWAP_REVIEW',
                'verdict': verdict,
                'review': True,
            }
    return resolved


def interpret_channels(resolved, fit):
    deltas = {}
    for channel in CHANNELS:
        item = resolved[channel]
        if item['value'] is None:
            continue
        deltas[channel] = (item['value'] - fit[channel]['center']) / fit[channel]['scale']
    pressure_delta = deltas.get('pressure')
    vibration_delta = deltas.get('vibration')
    # No bearing alarm should result from lower-than-usual vibration.
    robust_distance = hypot(
        (pressure_delta or 0.0) * 0.7,
        max(vibration_delta, 0.0) if vibration_delta is not None else 0.0,
    )
    if pressure_delta is None:
        driver = 'BEARING_VIBRATION'
    elif vibration_delta is None:
        driver = 'HIGH_DISCHARGE' if pressure_delta > 0 else 'LOW_DISCHARGE'
    elif abs(pressure_delta) * 0.7 > max(0, vibration_delta):
        driver = 'HIGH_DISCHARGE' if pressure_delta > 0 else 'LOW_DISCHARGE'
    else:
        driver = 'BEARING_VIBRATION'
    return robust_distance, pressure_delta, vibration_delta, driver


def probability(distance, fit, midpoint):
    # Sparse family fallback has greater uncertainty and a higher midpoint.
    correction = 0.55 if fit['basis'] == 'FAMILY_BASELINE' else 0
    return logistic(1.7 * (distance - midpoint - correction))


def evidence_note(resolved, fit):
    parts = [f"参考基线 {fit['fit_id']}（{fit['basis']}）"]
    for channel in CHANNELS:
        item = resolved[channel]
        if item['basis'] == 'SWAP_BIAS':
            verdict = item['verdict']
            parts.append(
                f"{CHANNEL_LABELS[channel]}换表偏差已核验 {item['offset']:+.3f}"
                f"（{verdict['old_meter']}→{verdict['new_meter']}，{verdict['overlap_points']} 个交叠点）"
            )
        elif item['basis'] == 'SWAP_REVIEW':
            verdict = item['verdict']
            parts.append(f"{CHANNEL_LABELS[channel]}换表偏差待核（{verdict['reason']}），读数只进复核")
    return '；'.join(parts)


def evidence_basis(resolved, alarm):
    bases = {item['basis'] for item in resolved.values()}
    if 'SWAP_REVIEW' in bases:
        return 'REFERENCE_CHANNEL_WITH_SWAP_REVIEW' if alarm else 'SWAP_BIAS_REVIEW'
    if 'SWAP_BIAS' in bases:
        return 'SWAP_BIAS_VERIFIED'
    return 'REFERENCE_FIT'


def channel_evidence(resolved):
    detail = {}
    for channel in CHANNELS:
        item = resolved[channel]
        verdict = item['verdict']
        detail[channel] = {
            'basis': item['basis'],
            'offset': item.get('offset'),
            'calibration_status': verdict['status'] if verdict else None,
            'old_meter': verdict['old_meter'] if verdict else None,
            'new_meter': verdict['new_meter'] if verdict else None,
            'recorded': verdict['recorded'] if verdict else None,
            'overlap_points': verdict['overlap_points'] if verdict else None,
        }
    return detail


def score_point(point, fit, threshold, midpoint, outlier_limit, resolutions=None):
    base = {
        'unit': point.unit, 'minute': point.minute,
        'vibration': point.vibration, 'pressure_kpa': point.pressure_kpa,
    }
    if point.defrost:
        return base | {'eligible': False, 'score': None, 'reason': 'DEFROST_HOLD', 'alarm': False}
    if not fit or fit['pressure'] is None or fit['vibration'] is None:
        return base | {'eligible': False, 'score': None, 'reason': 'NO_REFERENCE', 'alarm': False}
    resolved = resolve_channels(point, resolutions)
    note = evidence_note(resolved, fit)
    swap_detail = channel_evidence(resolved)
    review_channels = [channel for channel in CHANNELS if resolved[channel]['review']]
    if all(resolved[channel]['value'] is None for channel in CHANNELS):
        return base | {
            'eligible': False, 'score': None, 'alarm': False,
            'reason': 'SWAP_BIAS_REVIEW', 'review': True,
            'review_channels': review_channels,
            'evidence_basis': 'SWAP_BIAS_REVIEW',
            'evidence_note': note, 'evidence': swap_detail,
            'fit_id': fit['fit_id'],
        }
    distance, pressure_delta, vibration_delta, driver = interpret_channels(resolved, fit)
    if distance >= outlier_limit:
        return base | {
            'eligible': False, 'score': None, 'alarm': False, 'reason': 'DOMAIN_REVIEW',
            'distance': distance, 'driver': driver, 'fit_id': fit['fit_id'],
            'review': bool(review_channels), 'review_channels': review_channels,
            'evidence_basis': evidence_basis(resolved, False),
            'evidence_note': note, 'evidence': swap_detail,
        }
    confidence = probability(distance, fit, midpoint)
    alarm = confidence >= threshold
    if alarm:
        reason = driver
        eligible = True
        score = confidence
    elif review_channels:
        # 换表通道未核实，且剩余通道不足以报警：读数只能进复核，不给出正常结论。
        reason = 'SWAP_BIAS_REVIEW'
        eligible = False
        score = None
    else:
        reason = 'BASELINE_RANGE'
        eligible = True
        score = confidence
    return base | {
        'eligible': eligible,
        'score': score,
        'distance': distance,
        'alarm': alarm,
        'reason': reason,
        'pressure_z': pressure_delta,
        'vibration_z': vibration_delta,
        'fit_id': fit['fit_id'],
        'threshold': threshold,
        'review': bool(review_channels),
        'review_channels': review_channels,
        'evidence_basis': evidence_basis(resolved, alarm),
        'evidence_note': note,
        'evidence': swap_detail,
    }


def calculate(records, *, references, threshold=.8, midpoint=2.75, outlier_limit=18.0,
              resolutions=None):
    if not 0 < threshold < 1 or not isfinite(midpoint) or not midpoint > 0 or not outlier_limit > midpoint:
        raise ValueError('INVALID_ALARM_LIMITS')
    by_unit = {item['unit']: item for item in references}
    if len(by_unit) != len(references):
        raise ValueError('DUPLICATE_UNIT_REFERENCE')
    resolutions = resolutions or {}
    outcome = []
    for point in sorted(records, key=lambda item: (item.unit, item.minute)):
        fit = by_unit.get(point.unit)
        unit_resolutions = resolutions.get(point.unit) if fit else None
        outcome.append(score_point(point, fit, threshold, midpoint, outlier_limit, unit_resolutions))
    return outcome
