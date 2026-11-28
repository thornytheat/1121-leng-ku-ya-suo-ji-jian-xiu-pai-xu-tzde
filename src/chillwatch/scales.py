"""量纲归一化。

历史工况、交接读数和换表交叠读数都经过这里换算，保证训练基线与在线评分
使用同一把量尺（压力 kPa、振动 mm/s）。
"""
from __future__ import annotations

PRESSURE_SCALES = {'kPa': 1.0, 'bar': 100.0, 'MPa': 1000.0}
VIBRATION_SCALES = {'mm/s': 1.0, 'um/s': 0.001}

PRESSURE_UNIT = 'kPa'
VIBRATION_UNIT = 'mm/s'

# 仪表分辨率下限，与 duty_reference 的波动地板保持同一量尺。
PRESSURE_FLOOR = 12.0
VIBRATION_FLOOR = 0.08


def pressure_kpa(value: float, scale: str) -> float:
    try:
        factor = PRESSURE_SCALES[scale]
    except KeyError as error:
        raise ValueError('PRESSURE_UNIT_UNKNOWN') from error
    return value * factor


def vibration_mm_s(value: float, scale: str = VIBRATION_UNIT) -> float:
    try:
        factor = VIBRATION_SCALES[scale]
    except KeyError as error:
        raise ValueError('VIBRATION_UNIT_UNKNOWN') from error
    return value * factor


def normalize(value: float, scale: str, channel: str) -> float:
    if channel == 'pressure':
        return pressure_kpa(value, scale)
    if channel == 'vibration':
        return vibration_mm_s(value, scale)
    raise ValueError('CHANNEL_UNKNOWN')
