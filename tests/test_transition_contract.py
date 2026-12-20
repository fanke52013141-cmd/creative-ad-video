"""Editorial boundary tests use synthetic beats; no media generation or inspection."""
from copy import deepcopy
import unittest

from video_flow.contracts import FlowError
from video_flow.profiles import validate_schema
from video_flow.transition_contract import METHODS, validate_story, validate_storyboard


def _scene(name):
    return dict(id=name, scene_goal='看见脚步', action='奔跑', location='栈道',
                time='午后', characters=[], dialogue=[], duration_ms=1000)


def _shot(name, scene, order):
    return dict(id=name, scene_id=scene, order=order, duration_ms=1000,
                shot_size='特写', camera_position='低机位', primary_camera_motion='固定',
                beat='着地', action='向右奔跑', start_state='悬空', end_state='落地',
                axis='左至右', cut_motivation='步伐贯穿古今', lighting='侧光',
                sound='脚步', asset_bindings=[])


class TransitionContractTests(unittest.TestCase):
    def setUp(self):
        self.intent = dict(id='BR1', from_scene_id='OLD', to_scene_id='NOW',
                           purpose='跨越时代但保留运动感', bridge='同向落脚',
                           reveal='第二镜才出现现代鞋')
        self.story = dict(type='story', schema_version='0.2.0',
                          items=[_scene('OLD'), _scene('NOW')], transition_intents=[self.intent])
        self.edge = dict(id='E1', from_shot_id='S1', to_shot_id='S2', intent_id='BR1',
                         method='action_match', exit_cue='马蹄下落', entry_cue='鞋底同相位落地',
                         cut_cue='轮廓将触地面时', audio_bridge='j_cut', audio_cue='跑鞋声先入')
        self.board = dict(type='storyboard', schema_version='0.2.0',
                          items=[_shot('S1','OLD',1), _shot('S2','NOW',2)],
                          transition_edges=[self.edge])

    def test_j_cut_is_orthogonal_to_visible_edit(self):
        for method in METHODS:
            with self.subTest(method=method):
                self.edge['method'] = method
                self.assertIs(validate_schema('story', self.story), self.story)
                self.assertIs(validate_story(self.story), self.story)
                self.assertIs(validate_schema('storyboard', self.board), self.board)
                self.assertIs(validate_storyboard(self.board, self.story), self.board)

    def test_legacy_omission_still_works_without_synthesizing_cut(self):
        del self.story['transition_intents'], self.board['transition_edges']
        before = deepcopy(self.board)
        validate_storyboard(self.board, self.story)
        self.assertEqual(self.board, before)
        with self.assertRaisesRegex(FlowError, 'explicit edge array'):
            validate_storyboard(self.board, self.story, require_edges=True)

    def test_same_take_natural_occlusion_has_no_edge(self):
        self.story['transition_intents'] = []
        self.board['items'] = [self.board['items'][0]]
        self.board['items'][0].update(action='路人扫过镜头后仍在原场景', generation_mode='continuous_take')
        self.board['transition_edges'] = []
        validate_storyboard(self.board, self.story, require_edges=True)
        self.board['transition_edges'] = [self.edge]
        with self.assertRaisesRegex(FlowError, 'exactly one'):
            validate_storyboard(self.board, self.story)

    def test_ordinary_cut_needs_no_script_level_intent(self):
        self.story['transition_intents'] = []
        del self.edge['intent_id'], self.edge['audio_cue'], self.edge['audio_bridge']
        self.edge['method'] = 'straight_cut'
        validate_storyboard(self.board, self.story)
        self.edge['audio_bridge'] = 'none'
        validate_storyboard(self.board, self.story)

    def test_each_authored_intent_requires_a_real_story_scene(self):
        self.intent['to_scene_id'] = 'S2'
        with self.assertRaisesRegex(FlowError, 'unknown narrative scene'):
            validate_story(self.story)

    def test_story_and_edge_ids_unique_and_exact(self):
        self.story['transition_intents'].append(deepcopy(self.intent))
        with self.assertRaisesRegex(FlowError, 'duplicate transition intent'):
            validate_story(self.story)
        self.story['transition_intents'].pop()
        self.board['items'].append(_shot('S3','NOW',3))
        self.board['transition_edges'].append(dict(self.edge, from_shot_id='S2', to_shot_id='S3'))
        with self.assertRaisesRegex(FlowError, 'duplicate edge id'):
            validate_storyboard(self.board, self.story)

    def test_no_skip_reverse_repeated_or_self_boundary(self):
        self.board['items'].append(_shot('S3','NOW',3))
        e2 = dict(self.edge, id='E2', from_shot_id='S2', to_shot_id='S3')
        del e2['intent_id']
        self.board['transition_edges'].append(e2)
        validate_storyboard(self.board, self.story)
        for left, right in [('S1','S3'), ('S2','S1'), ('S2','S2'), ('S2','S3')]:
            with self.subTest(left=left, right=right):
                self.edge.update(from_shot_id=left,to_shot_id=right)
                with self.assertRaisesRegex(FlowError, 'adjacent shots'):
                    validate_storyboard(self.board, self.story)

    def test_requires_authored_intent_assignment(self):
        del self.board['transition_edges']
        with self.assertRaisesRegex(FlowError, 'explicit edge array'):
            validate_storyboard(self.board, self.story)
        self.board['transition_edges'] = []
        with self.assertRaisesRegex(FlowError, 'exactly one'):
            validate_storyboard(self.board, self.story)
        del self.edge['intent_id']
        self.board['transition_edges'] = [self.edge]
        with self.assertRaisesRegex(FlowError, 'unassigned'):
            validate_storyboard(self.board, self.story)

    def test_wrong_story_mapping_is_not_accepted(self):
        self.edge['intent_id'] = 'BR9'
        with self.assertRaisesRegex(FlowError, 'unknown story transition'):
            validate_storyboard(self.board, self.story)
        self.edge['intent_id'] = 'BR1'
        self.intent['from_scene_id'] = 'NOW'
        with self.assertRaisesRegex(FlowError, 'scene pair mismatch'):
            validate_storyboard(self.board, self.story)
        self.board['items'][0]['scene_id'] = 'NOW'
        validate_storyboard(self.board, self.story)

    def test_same_scene_distinct_beats_but_no_double_consumption(self):
        self.intent['from_scene_id'] = 'NOW'
        self.board['items'][0]['scene_id'] = 'NOW'
        self.board['items'].append(_shot('S3','NOW',3))
        self.board['transition_edges'].append(dict(self.edge, id='E2', from_shot_id='S2', to_shot_id='S3'))
        with self.assertRaisesRegex(FlowError, 'already assigned'):
            validate_storyboard(self.board, self.story)

    def test_audio_only_bridge_requires_specific_cue(self):
        for bridge in ['j_cut', 'l_cut', 'none', None]:
            with self.subTest(bridge=bridge):
                edge = deepcopy(self.edge)
                if bridge:
                    edge['audio_bridge'] = bridge
                else:
                    del edge['audio_bridge']
                if bridge in {'j_cut','l_cut'}:
                    edge.pop('audio_cue')
                self.board['transition_edges'] = [edge]
                with self.assertRaises(FlowError):
                    validate_schema('storyboard', self.board)
                with self.assertRaisesRegex(FlowError, 'bridge'):
                    validate_storyboard(self.board, self.story)

    def test_empty_multiple_lines_and_unknown_fields_rejected(self):
        for key, value in [('exit_cue','  '),('entry_cue','a\nb'),('extra','unknown'),
                           ('cut_cue','edge\r\n'),('method','time_travel')]:
            with self.subTest(key=key):
                self.board['transition_edges'] = [dict(self.edge, **{key:value})]
                with self.assertRaises(FlowError):
                    validate_storyboard(self.board, self.story)
