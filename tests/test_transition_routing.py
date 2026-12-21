"""Exercise timing, renderer ownership, and safe post routing beyond the CLI fixture."""
from copy import deepcopy
import unittest

from tests.test_dynamic_planning import PROFILE, shot
from tests import test_scoped_prompt_edit as scoped_fixture
from video_flow.contracts import FlowError
from video_flow.dynamic_prompts import render_dynamic
from video_flow.production_plan import build_production_plan, validate_production_plan
from video_flow.transition_routing import handoff_text


def edge(**overrides):
    return dict(dict(id='E001', from_shot_id='S001', to_shot_id='S002',
        method='action_match', exit_cue='马蹄向右落', entry_cue='右脚向右落', cut_cue='触地时'), **overrides)


class TransitionRoutingTests(unittest.TestCase):
    def test_match_cut_stays_in_one_segment_and_needs_no_editor_file(self):
        data = {'items': [shot(1), shot(2)], 'transition_edges': [edge()]}
        plan = build_production_plan(data, PROFILE)
        self.assertEqual(1, len(plan['segments']))
        self.assertIsNone(handoff_text(plan['transition_routes']))
        self.assertEqual([edge()], plan['segments'][0]['transition_edges'])
        self.assertEqual([], plan['segments'][0]['transition_handles'])

    def test_post_only_methods_force_exact_boundary_even_in_same_scene(self):
        for style in [dict(method='roll_match'), dict(method='reflection_match'), dict(method='fade'),
                      dict(method='dissolve'), dict(audio_bridge='l_cut', audio_cue='保留第一镜钟声尾音')]:
            with self.subTest(style=style):
                data = {'items': [shot(1, 2000), shot(2)], 'transition_edges': [edge(**style)]}
                plan = build_production_plan(data, PROFILE)
                first, second = plan['segments']
                route, = plan['transition_routes']
                self.assertEqual(4000, first['generation_duration_ms'])
                self.assertEqual(('post', 2000, 0),
                    (route['execution'], route['from_local_ms'], route['to_local_ms']))
                self.assertEqual(['马蹄向右落'], [p['cue'] for p in first['transition_handles']])
                self.assertEqual(['右脚向右落'], [p['cue'] for p in second['transition_handles']])
                self.assertEqual([], first['transition_edges'])
                self.assertIn('V001 / SPAN0001 / 2000 ms', handoff_text(plan['transition_routes']))
                self.assertEqual('start 2', plan['boards'][1]['panels'][0]['composition'])
                tampered = deepcopy(plan)
                tampered['segments'][1]['transition_handles'][0]['cue'] = '搞错另一镜'
                with self.assertRaisesRegex(FlowError, 'handles differ'):
                    validate_production_plan(tampered, data, PROFILE)

    def test_source_continuation_is_not_an_extra_editorial_boundary(self):
        data = {'items': [shot(1, 22000, split_points_ms=[12000],
                                  split_states={'12000': '重新取仍未落地的马蹄'}), shot(2)],
                'transition_edges': [edge(method='dissolve')]}
        plan = build_production_plan(data, dict(PROFILE, max_duration_ms=12000))
        self.assertEqual(3, len(plan['segments']))
        self.assertEqual([], plan['segments'][0]['transition_handles'])
        route, = plan['transition_routes']
        self.assertEqual(('SPAN0002', 'SPAN0003', 10000),
            (route['from_span_id'], route['to_span_id'], route['from_local_ms']))

    def test_compiler_owns_the_cut_and_leaves_natural_occlusion(self):
        segment, refs = scoped_fixture.ScopedEdits().segment(False)
        segment['transition_edges'] = [edge(from_shot_id='S1', to_shot_id='S2')]
        segment['transition_handles'] = []
        rows = [dict(r, action='花枝从镜头前掠过。', camera='平拍', sound='现场声') for r in segment['timeline']]
        result = render_dynamic({'timeline': rows}, segment, refs, {'supports_audio': True})
        self.assertEqual(1, result['prompt'].count('动作匹配切'))
        self.assertEqual(1, result['prompt'].count('接镜：右脚向右落'))
        rows[0]['action'] = '人物拍手时硬切。'
        with self.assertRaisesRegex(FlowError, 'unapproved transition'):
            render_dynamic({'timeline': rows}, segment, refs, {'supports_audio': True})
        rows[0]['action'] = '人物拍手。'
        rows[0]['transition'] = '拍手时直切。'
        with self.assertRaisesRegex(FlowError, 'cannot add/replace'):
            render_dynamic({'timeline': rows}, segment, refs, {'supports_audio': True})
