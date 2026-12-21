"""Request grouping remains independent from editorial and opening-image coverage."""
from copy import deepcopy
import unittest

from tests.test_dynamic_planning import PROFILE, shot
from tests.test_transition_routing import edge
from video_flow import quad
from video_flow.contracts import FlowError
from video_flow.production_plan import build_production_plan, validate_production_plan

Q = dict(PROFILE, segment_layout=quad.LAYOUT, max_images=30)


class QuadTests(unittest.TestCase):
    def test_cross_scene_requires_explicit_group_and_approved_cut(self):
        data = {'items': [shot(1, generation_group='G'), shot(2, scene_id='B', generation_group='G')]}
        self.assertEqual(len(build_production_plan(data, Q)['segments']), 2)
        data['transition_edges'] = [edge()]
        self.assertEqual(len(build_production_plan(data, PROFILE)['segments']), 2)
        plan = build_production_plan(data, Q)
        self.assertEqual(len(plan['segments']), 1)
        self.assertEqual(plan['transition_routes'][0]['execution'], 'generation')
        data['items'][1]['generation_group'] = 'H'
        self.assertEqual(len(build_production_plan(data, Q)['segments']), 2)
        with self.assertRaisesRegex(FlowError, 'shared generation_group'):
            validate_production_plan(plan, data, Q)
        data['items'][1]['scene_id'] = 'SC001'
        self.assertEqual(len(build_production_plan(data, Q)['segments']), 2)

    def test_post_and_protected_shots_stay_separate(self):
        data = {'items': [shot(1, generation_group='G'), shot(2, scene_id='B', generation_group='G')]}
        for opts in [dict(method='reflection_match'), dict(audio_bridge='j_cut', audio_cue='先闻蹄声')]:
            data['transition_edges'] = [edge(**opts)]
            self.assertEqual(len(build_production_plan(data, Q)['segments']), 2)
        data['transition_edges'] = [edge()]
        data['items'][1]['force_independent'] = True
        with self.assertRaisesRegex(FlowError, 'independent_reason'):
            build_production_plan(data, Q)
        data['items'][1]['independent_reason'] = '必须锁定最后一帧'
        self.assertEqual(len(build_production_plan(data, Q)['segments']), 2)

    def test_request_ceiling_never_overrides_a_stricter_platform(self):
        data = {'items': [shot(1, 15000), shot(2, 15000), shot(3, 6000)]}
        plan = build_production_plan(data, dict(Q, max_duration_ms=45000))
        self.assertEqual([s['generation_duration_ms'] for s in plan['segments']], [30000, 6000])
        for p in (dict(Q, max_duration_ms=15000), dict(Q, supports_multi_shot=False), dict(Q, max_images=2)):
            self.assertEqual(len(build_production_plan(data, p)['segments']), 3)
        long = {'items': [shot(1, 31000, generation_mode='continuous_take')]}
        with self.assertRaisesRegex(FlowError, 'exceeds capacity'):
            build_production_plan(long, Q, source_shot_limit=None)

    def test_six_cuts_fit_one_quad_and_six_independent_references(self):
        data = {'items': [shot(i, 3000, quad_anchor=i in (1, 2, 4, 6)) for i in range(1, 7)]}
        plan = build_production_plan(data, Q)
        self.assertEqual(len(plan['boards']), 6)
        seg, = plan['segments']
        self.assertEqual(seg['padding'], [])
        shots = {s['id']: s for s in data['items']}
        blocks = quad.cells(seg, shots)
        self.assertEqual([len(b) for b in blocks], [1, 2, 2, 1])
        self.assertEqual(sum(blocks, []), seg['source_spans'])
        bad = deepcopy(data)
        bad['items'][2]['quad_anchor'] = True
        with self.assertRaisesRegex(FlowError, 'four anchors'):
            build_production_plan(bad, Q)

    def test_long_take_uses_one_real_frame_and_no_invented_frames(self):
        data = {'items': [shot(1, 30000, generation_mode='continuous_take')]}
        seg, = build_production_plan(data, Q)['segments']
        html = quad.cards([seg], {'S001': data['items'][0]}, {'SPAN0001': 'first.png'})
        self.assertEqual(html.count('<img '), 1)
        self.assertEqual(html.count('空位'), 3)
        self.assertIn('00:30', html)
