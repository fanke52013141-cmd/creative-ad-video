"""Dynamic video-plan cases for first-frame-led production."""
import unittest

from video_flow.contracts import FlowError
from video_flow.production_plan import build_production_plan, validate_production_plan


PROFILE = {
    'mode': 'reference', 'prompt_style': 'dynamic',
    'min_duration_ms': 4000, 'max_duration_ms': 30000,
    'max_continuous_take_duration_ms': 45000,
    'max_images': 6, 'supports_multi_shot': True,
}


def shot(index, duration=5000, **extra):
    result = {
        'id': f'S{index:03d}', 'scene_id': 'SC001', 'order': index,
        'duration_ms': duration, 'action': f'action {index}',
        'start_state': f'start {index}', 'end_state': f'end {index}',
        'reference_keys': [f'CHAR{index:03d}.look'],
        'supplemental_reference_keys': [f'PROP{index:03d}.key'],
    }
    result.update(extra)
    return result


class DynamicPlanningTests(unittest.TestCase):
    def test_adjacent_simple_shots_share_a_multi_shot_request_and_first_frames(self):
        data = {'items': [shot(1), shot(2), shot(3)]}
        plan = build_production_plan(data, PROFILE)
        self.assertEqual(len(plan['segments']), 1)
        self.assertEqual(plan['segments'][0]['generation_style'], 'multi_shot')
        self.assertEqual(plan['segments'][0]['generation_duration_ms'], 15000)
        self.assertEqual([board['kind'] for board in plan['boards']], ['single_frame'] * 3)
        self.assertEqual([board['panels'][0]['frame_role'] for board in plan['boards']], ['first_frame'] * 3)
        self.assertEqual([board['panels'][0]['source_time_ms'] for board in plan['boards']], [0, 0, 0])
        self.assertEqual(plan['boards'][1]['panels'][0]['composition'], 'start 2')
        self.assertEqual(validate_production_plan(plan, data, PROFILE), plan)

    def test_force_independent_splits_a_generation_request(self):
        data = {'items': [shot(1), shot(2, force_independent=True), shot(3)]}
        plan = build_production_plan(data, PROFILE)
        self.assertEqual([[span['shot_id'] for span in segment['source_spans']]
                          for segment in plan['segments']], [['S001'], ['S002'], ['S003']])

    def test_capacity_counts_shot_frames_and_supplemental_assets_only(self):
        data = {'items': [shot(1), shot(2), shot(3)]}
        # Three frames plus three distinct supplemental assets exceeds six once S004 is added.
        data['items'].append(shot(4))
        plan = build_production_plan(data, PROFILE)
        self.assertEqual([len(segment['source_spans']) for segment in plan['segments']], [3, 1])

    def test_old_frozen_policy_can_still_use_the_45_second_provider_limit(self):
        data = {'items': [shot(1, duration=45000, generation_mode='continuous_take')]}
        plan = build_production_plan(data, PROFILE, source_shot_limit=None)
        self.assertEqual(plan['segments'][0]['generation_style'], 'continuous_take')
        self.assertEqual(plan['segments'][0]['generation_duration_ms'], 45000)
        self.assertEqual(len(plan['boards']), 1)
        with self.assertRaisesRegex(FlowError, 'exceeds capacity'):
            build_production_plan({'items': [shot(1, duration=46000,
                                                   generation_mode='continuous_take')]}, PROFILE, source_shot_limit=None)

    def test_split_continuation_requires_and_uses_a_distinct_first_frame(self):
        data = {'items': [shot(1, duration=24000, split_points_ms=[12000])]}
        profile = dict(PROFILE, max_duration_ms=12000)
        with self.assertRaisesRegex(FlowError, 'split_states'):
            build_production_plan(data, profile)
        data['items'][0]['split_states'] = {'12000': 'hand has stopped above the phone'}
        plan = build_production_plan(data, profile)
        self.assertEqual(len(plan['segments']), 2)
        self.assertEqual(len(plan['boards']), 2)
        self.assertEqual(plan['boards'][0]['panels'][0]['source_time_ms'], 0)
        self.assertEqual(plan['boards'][1]['panels'][0]['composition'], 'hand has stopped above the phone')
        self.assertEqual(validate_production_plan(plan, data, profile), plan)
        plan['boards'][1]['panels'][0]['composition'] = 'start 1'
        with self.assertRaisesRegex(FlowError, 'actual start state'):
            validate_production_plan(plan, data, profile)

    def test_keep_exchange_together_and_avoid_short_tail(self):
        data = {'items': [shot(1, 12000), shot(2, 11000, continuity_group='question'),
                          shot(3, 9000, continuity_group='question')]}
        plan = build_production_plan(data, PROFILE)
        self.assertEqual([s['generation_duration_ms'] for s in plan['segments']], [12000, 20000])
        data = {'items': [shot(1, 20000), shot(2, 10000), shot(3, 2000)]}
        plan = build_production_plan(data, PROFILE)
        self.assertEqual([s['generation_duration_ms'] for s in plan['segments']], [20000, 12000])

    def test_reject_keyframe_or_duplicate(self):
        data = {'items': [shot(1)]}
        plan = build_production_plan(data, PROFILE)
        plan['boards'][0]['panels'][0]['frame_role'] = 'keyframe'
        with self.assertRaisesRegex(FlowError, 'first frame'):
            validate_production_plan(plan, data, PROFILE)


if __name__ == '__main__':
    unittest.main()
