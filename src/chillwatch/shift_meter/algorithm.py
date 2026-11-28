from __future__ import annotations

from .contracts import MeterReading

from collections import defaultdict
from dataclasses import asdict

from ..scales import pressure_kpa, vibration_mm_s


__all__ = ['calculate', 'packet_rejection', 'pressure_kpa', 'resolve_packet', 'vibration_mm_s']


def packet_rejection(reading, cutoff):
    if reading.minute >= cutoff or reading.reported > cutoff:
        return 'AFTER_HANDOFF'
    if reading.reported < reading.minute:
        return 'CLOCK_INVERTED'
    try:
        vibration = vibration_mm_s(reading.vibration, reading.vibration_scale)
    except ValueError:
        return 'UNIT_UNSUPPORTED'
    if not 0 <= vibration <= 60:
        return 'SENSOR_SATURATION'
    try:
        pressure = pressure_kpa(reading.pressure, reading.scale)
    except ValueError:
        return 'UNIT_UNSUPPORTED'
    if not 100 <= pressure <= 2200:
        return 'PRESSURE_OUTSIDE_SENSOR'
    return None


def resolve_packet(group):
    latest = max(item.revision for item in group)
    revisions = [item for item in group if item.revision == latest]
    # 指纹用归一化后的读数，同一物理量写成不同单位不算冲突。
    fingerprints = {
        (round(pressure_kpa(item.pressure, item.scale), 8),
         round(vibration_mm_s(item.vibration, item.vibration_scale), 8),
         item.defrost)
        for item in revisions
    }
    if len(fingerprints) > 1:
        return None, len(group)
    canonical = min(revisions, key=lambda item: (item.reported, item.scale, item.pressure))
    return canonical, len(group) - 1


def evidence(reading, status, reason, superseded=0):
    accepted = status == 'accepted'
    return {
        **asdict(reading),
        'pressure_kpa': pressure_kpa(reading.pressure, reading.scale) if accepted else None,
        'vibration_mm_s': vibration_mm_s(reading.vibration, reading.vibration_scale) if accepted else None,
        'status': status,
        'reason': reason,
        'superseded': superseded,
    }


def calculate(records, *, cutoff):
    groups = defaultdict(list)
    result = []
    for reading in records:
        reason = packet_rejection(reading, cutoff)
        if reason:
            result.append(evidence(reading, 'excluded', reason))
        else:
            groups[reading.unit, reading.minute].append(reading)
    for key in sorted(groups):
        selected, repeats = resolve_packet(groups[key])
        if selected is None:
            representative = min(groups[key], key=lambda item: (item.revision, item.reported, item.pressure, item.vibration, item.scale, item.defrost))
            result.append(evidence(representative, 'excluded', 'REVISION_CONFLICT', repeats))
            continue
        result.append(evidence(selected, 'accepted', 'NORMALIZED', repeats))
    return sorted(result, key=lambda row: (row['unit'], row['minute'], row['reported'], row['reason']))
