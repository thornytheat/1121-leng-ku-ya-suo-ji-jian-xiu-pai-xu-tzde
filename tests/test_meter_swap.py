import pytest

from chillwatch.pipeline import run
from chillwatch.persistence_filter import evaluate as persist
from chillwatch.robust_alarm import evaluate, resolve_swaps, sample_rows, evidence_rows, swap_ledger_rows


def fit(vibration_center=3.0, pressure_center=1000.0):
    return {'unit': 'F1', 'basis': 'INDIVIDUAL_BASELINE',
            'pressure': {'center': pressure_center, 'scale': 12},
            'vibration': {'center': vibration_center, 'scale': .2}, 'fit_id': 'shift-a'}


def measure(minute=77, **changes):
    return {'unit': 'F1', 'minute': minute, 'pressure_kpa': 1000, 'vibration': 3.0,
            'defrost': False} | changes


def overlap(minute, old, new, condition='LOAD=70%', duty='早班', defrost=False):
    return {'minute': minute, 'old': old, 'new': new, 'condition': condition,
            'duty': duty, 'defrost': defrost}


def calibration(recorded, points, *, old='A', new='B', revision=1, channel='vibration', unit='F1'):
    return {'unit': unit, 'channel': channel, 'recorded': recorded, 'revision': revision,
            'old_meter': old, 'new_meter': new, 'overlap': points}


def change(*, at=540, old='A', new='B', channel='vibration', unit='F1'):
    return {'unit': unit, 'channel': channel, 'at': at, 'old_meter': old, 'new_meter': new}


def verified_points(bias=1.0):
    return [overlap(541, 3.0, 3.0 + bias), overlap(543, 3.2, 3.2 + bias), overlap(545, 2.9, 2.9 + bias)]


def test_verified_bias_lets_new_meter_continue_the_sustained_alarm():
    swaps = resolve_swaps([change()], [calibration(545, verified_points(1.0))], as_of=590)
    assert swaps['F1']['vibration']['status'] == 'BIAS_VERIFIED'
    rows = evaluate([measure(minute=570, vibration=5.1), measure(minute=580, vibration=5.1)],
                    references=[fit()], resolutions=swaps)['records']
    # 未修正的 5.1 早已越界；修正后 4.1 仍在告警区间，而不是被误当作基线。
    assert all(row['alarm'] and row['eligible'] for row in rows)
    assert all(row['evidence_basis'] == 'SWAP_BIAS_VERIFIED' for row in rows)
    assert all(row['evidence']['vibration']['offset'] == pytest.approx(1.0) for row in rows)


def test_unverified_bias_routes_swapped_channel_to_review():
    swaps = resolve_swaps([change()], [calibration(545, verified_points()[:2])], as_of=590)
    assert swaps['F1']['vibration']['status'] == 'BIAS_UNVERIFIED'
    rows = evaluate([measure(minute=570, vibration=9.0)], references=[fit()], resolutions=swaps)['records']
    row = rows[0]
    assert row['reason'] == 'SWAP_BIAS_REVIEW'
    assert row['alarm'] is False and row['eligible'] is False
    assert row['score'] is None
    assert row['review_channels'] == ['vibration']


def test_unswapped_channel_still_confirms_persistent_alarm():
    swaps = resolve_swaps([change()], [calibration(545, verified_points()[:1])], as_of=590)
    rows = evaluate([
        measure(minute=570, pressure_kpa=1100, vibration=9.0),
        measure(minute=580, pressure_kpa=1100, vibration=9.0),
    ], references=[fit()], resolutions=swaps)['records']
    assert all(row['alarm'] for row in rows)
    assert all(row['reason'] == 'HIGH_DISCHARGE' for row in rows)
    assert all(row['review_channels'] == ['vibration'] for row in rows)
    streaks = persist([dict(row, duty='早班') for row in rows])['records'][0]
    assert streaks['decision'] == 'CONFIRMED'
    assert streaks['persisted'] == 2
    assert streaks['review'] == {'SWAP_REVIEW:vibration': 2}


def test_late_calibration_is_sealed_and_cannot_rewrite_handoff_verdict():
    points = verified_points(1.0)
    rec = calibration(540, points)
    late = calibration(600, verified_points(0.0), revision=2)
    at_handoff = resolve_swaps([change()], [rec, late], as_of=590)
    assert at_handoff['F1']['vibration']['offset'] == pytest.approx(1.0)
    assert at_handoff['F1']['vibration']['status'] == 'BIAS_VERIFIED'
    sealed = at_handoff['F1']['vibration']['sealed']
    assert len(sealed) == 1
    assert sealed[0]['reason'] == 'LATE_CALIBRATION_SEALED'
    assert sealed[0]['would_have_offset'] == pytest.approx(0.0)
    assert sealed[0]['would_change_verdict'] is True
    # 若交给“事后视角”，结论会变成 0 偏差；但交班那班仍用 1.0。
    after = resolve_swaps([change()], [rec, late], as_of=610)
    assert after['F1']['vibration']['offset'] == pytest.approx(0.0)


def test_mixed_operating_conditions_cannot_establish_a_bias():
    points = [
        overlap(541, 3.0, 4.0, condition='LOAD=70%'),
        overlap(543, 3.1, 4.1, condition='LOAD=70%'),
        overlap(545, 3.0, 4.0, condition='LOAD=55%'),
    ]
    verdict = resolve_swaps([change()], [calibration(548, points)], as_of=590)['F1']['vibration']
    assert verdict['status'] == 'BIAS_UNVERIFIED'
    assert verdict['reason'] == 'MIXED_OPERATING_CONDITION'
    assert verdict['offset'] is None


def test_scattered_overlap_points_are_unverified():
    points = [
        overlap(541, 3.0, 4.0), overlap(543, 3.1, 4.1), overlap(545, 3.0, 4.3),
        overlap(547, 3.2, 4.6),
    ]
    verdict = resolve_swaps([change()], [calibration(548, points)], as_of=590)['F1']['vibration']
    assert verdict['status'] == 'BIAS_UNVERIFIED'
    assert verdict['reason'] == 'INCONSISTENT_OVERLAP'


def test_calibration_for_a_different_meter_pair_is_not_adopted():
    other = calibration(545, verified_points(1.0), old='X', new='Y')
    verdict = resolve_swaps([change()], [other], as_of=590)['F1']['vibration']
    assert verdict['status'] == 'BIAS_UNVERIFIED'
    assert verdict['reason'] == 'METER_IDENTITY_MISMATCH'


def test_bias_only_applies_after_the_swap_takes_effect():
    swaps = resolve_swaps([change(at=565)], [calibration(545, verified_points(1.0))], as_of=590)
    before, after = evaluate([
        measure(minute=560, vibration=5.1),
        measure(minute=570, vibration=5.1),
    ], references=[fit()], resolutions=swaps)['records']
    assert before['evidence_basis'] == 'REFERENCE_FIT'
    assert after['evidence_basis'] == 'SWAP_BIAS_VERIFIED'


def test_point_check_samples_are_reproducible_from_the_evidence():
    swaps = resolve_swaps([change()], [calibration(545, verified_points(1.0))], as_of=590)
    samples = sample_rows(swaps)
    assert len(samples) == 3
    for sample in samples:
        assert sample['delta'] == pytest.approx(sample['new'] - sample['old'])
        assert sample['status'] == 'BIAS_VERIFIED'
        assert sample['adopted_offset'] == pytest.approx(1.0)
    adoption = {row['unit']: row for row in evidence_rows(swaps)}
    assert adoption['F1']['status'] == 'BIAS_VERIFIED'
    assert adoption['F1']['sealed_records'] == 0


def test_defrost_overlap_cannot_enter_the_bias_estimate():
    points = verified_points(1.0) + [overlap(550, 3.0, 20.0, defrost=True)]
    verdict = resolve_swaps([change()], [calibration(552, points)], as_of=590)['F1']['vibration']
    assert verdict['offset'] == pytest.approx(1.0)
    assert verdict['overlap_points'] == 3


def test_invalid_calibration_configuration_is_explicit():
    with pytest.raises(ValueError, match='INVALID_CALIBRATION_CHANNEL'):
        resolve_swaps([change(channel='temperature')], [], as_of=590)
    with pytest.raises(ValueError, match='INVALID_CALIBRATION_RECORD'):
        resolve_swaps([change()], [{'unit': 'F1', 'channel': 'vibration', 'recorded': 'late'}], as_of=590)


def test_um_per_second_reading_uses_the_same_ruler():
    from chillwatch import scales
    from chillwatch.shift_meter import evaluate as ingest

    assert scales.vibration_mm_s(3470, 'um/s') == pytest.approx(3.47)
    rows = ingest([
        {'unit': 'F1', 'minute': 570, 'reported': 571, 'pressure': 1000, 'scale': 'kPa',
         'vibration': 3470, 'vibration_scale': 'um/s', 'defrost': False, 'revision': 1},
    ], cutoff=590)['records']
    assert rows[0]['vibration'] == 3470
    assert rows[0]['vibration_mm_s'] == pytest.approx(3.47)

    # 同一物理读数，无论注成 mm/s 还是 um/s，评分与告警结论一致。
    plain = evaluate([measure(vibration=3.47)], references=[fit(vibration_center=3.4)])['records'][0]
    scaled = evaluate([measure(vibration=3470, vibration_scale='um/s')],
                      references=[fit(vibration_center=3.4)])['records'][0]
    assert scaled['score'] == pytest.approx(plain['score'])
    assert scaled['alarm'] == plain['alarm']


def test_fixture_um_per_second_reading_is_judged_on_the_ruler():
    result = run()
    meter = {
        row['minute']: row for row in result['stages'][0]['records'] if row['unit'] == 'F-10'
    }
    # F-10 在 570 分钟把振动注成 um/s，物理量与 560 分钟的 mm/s 读数相同。
    assert meter[570]['vibration'] == pytest.approx(3470)
    assert meter[570]['vibration_scale'] == 'um/s'
    assert meter[570]['vibration_mm_s'] == pytest.approx(3.47)
    assert meter[560]['vibration_mm_s'] == pytest.approx(3.47)
    # 进入评分时两条读数已在同一把量尺上。
    scored = {
        row['minute']: row for row in result['stages'][2]['records'] if row['unit'] == 'F-10'
    }
    assert scored[570]['vibration'] == pytest.approx(scored[560]['vibration'])


def test_conditions_that_agree_on_the_same_bias_still_verify_it():
    points = [
        overlap(541, 3.0, 4.0, condition='LOAD=70%'),
        overlap(543, 3.1, 4.1, condition='LOAD=70%'),
        overlap(545, 3.0, 4.0, condition='LOAD=70%'),
        overlap(547, 3.2, 4.2, condition='LOAD=55%'),
        overlap(549, 3.1, 4.1, condition='LOAD=55%'),
        overlap(551, 3.0, 4.0, condition='LOAD=55%'),
    ]
    verdict = resolve_swaps([change()], [calibration(553, points)], as_of=590)['F1']['vibration']
    assert verdict['status'] == 'BIAS_VERIFIED'
    assert verdict['offset'] == pytest.approx(1.0)


def test_conditions_with_different_bias_offsets_are_not_averaged():
    points = [
        overlap(541, 3.0, 4.0, condition='LOAD=70%'),
        overlap(543, 3.1, 4.1, condition='LOAD=70%'),
        overlap(545, 3.0, 4.0, condition='LOAD=70%'),
        overlap(547, 3.2, 5.4, condition='LOAD=55%'),
        overlap(549, 3.1, 5.3, condition='LOAD=55%'),
        overlap(551, 3.0, 5.2, condition='LOAD=55%'),
    ]
    verdict = resolve_swaps([change()], [calibration(553, points)], as_of=590)['F1']['vibration']
    assert verdict['status'] == 'BIAS_UNVERIFIED'
    assert verdict['reason'] == 'MIXED_OPERATING_CONDITION'
    assert verdict['offset'] is None


def test_fixture_covers_verified_review_and_sealed_paths():
    result = run()
    recon = result['reconciliation']
    by_unit = {row['unit']: row for row in recon['meter_swap']}
    assert by_unit['F-04']['status'] == 'BIAS_VERIFIED'
    assert by_unit['F-05']['status'] == 'BIAS_VERIFIED'
    assert by_unit['F-09']['status'] == 'BIAS_UNVERIFIED'
    assert by_unit['F-11']['status'] == 'BIAS_UNVERIFIED'
    assert by_unit['F-12']['status'] == 'BIAS_VERIFIED'
    ledger = {(row['unit'], row['kind']) for row in recon['meter_swap_ledger']}
    assert ('F-05', 'SEALED') in ledger
    assert len(recon['meter_swap_samples']) >= 3
    rows = {row['unit']: row for row in result['rows']}
    # 换表偏差已核验的 F-12 用新表读数继续判持续告警。
    assert rows['F-12']['status'] == '已排检'
    assert rows['F-12']['evidence'] == '换表偏差已核验'
    # 偏差未核实的 F-11 只进复核，没有持续告警。
    assert rows['F-11']['records'] == 0
    assert rows['F-11']['review'] == 4
    assert rows['F-11']['reason'] == 'SWAP_BIAS_REVIEW'
    # 未换通道（压力）的持续异常照常确认。
    assert rows['F-09']['records'] >= 2
    assert rows['F-09']['evidence'] == '参考通道确认·换表通道复核'
    assert rows['F-09']['review'] >= 2
    assert result['metrics']['待复核'] == 2
