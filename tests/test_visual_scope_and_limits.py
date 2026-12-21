"""Editorial source limits and boundary-scoped first frames; synthetic data only."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from tests.test_cli_entry_modes import BRIEF, ROOT, cli
from tests.test_dynamic_planning import PROFILE
from tests import test_v02_pipeline as fixtures
from video_flow.contracts import FlowError, SOURCE_SHOT_MAX_DURATION_MS
from video_flow.frame_scope import frame_rules
from video_flow.production_plan import build_production_plan, validate_production_plan
from video_flow.production_runtime import check_artifact, plan_from_inputs, slice_packet
from video_flow.profiles import load_production_bundle
from video_flow.registry import storyboard_check
from video_flow.storage import digest, read, write
from video_flow.templates import build_candidate_template


def synthetic_inputs(first, second=2000):
    data = fixtures.f01_artifacts()
    data.pop('assets')
    data.pop('edit_sound')
    data['story']['items'] = [dict(data['story']['items'][0], duration_ms=first + second)]
    data['storyboard']['items'] = data['storyboard']['items'][:2]
    for current, duration in zip(data['storyboard']['items'], (first, second)):
        current['duration_ms'] = duration
        for binding in current['asset_bindings']:
            binding['visible_in_first_frame'] = True
    data['storyboard']['transition_edges'] = [{
        'id': 'E001', 'from_shot_id': 'S001', 'to_shot_id': 'S002', 'method': 'straight_cut',
        'exit_cue': '手停在笔杆上', 'entry_cue': '继续落笔', 'cut_cue': '停笔后',
    }]
    data['story']['transition_intents'] = []
    data['brief'] = dict(read(BRIEF), duration_seconds=(first + second) / 1000)
    data['storyboard']['frame_rule_scope'] = {'brief': {'0': [], '1': []}, 'style': {'LIGHT': 'all'}}
    return data


class VisualScopeAndLimitsTests(unittest.TestCase):
    def test_source_boundaries_are_distinct_from_whole_film_and_platform_capacity(self):
        for mode in ('adaptive', 'independent', 'continuous_take'):
            with self.subTest(mode=mode):
                at_limit = synthetic_inputs(30000)
                at_limit['storyboard']['items'][0]['generation_mode'] = mode
                self.assertIs(storyboard_check(at_limit['storyboard'], at_limit), at_limit['storyboard'])
                planned = build_production_plan(at_limit['storyboard'], PROFILE)
                self.assertEqual(sum(s['source_end_ms'] - s['source_start_ms']
                                     for v in planned['segments'] for s in v['source_spans']), 32000)
                for duration in (30001, 31000):
                    over = synthetic_inputs(duration)
                    over['storyboard']['items'][0].update(
                        generation_mode=mode, split_points_ms=[12000], split_states={'12000': '中途起态'})
                    legacy = build_production_plan(over['storyboard'], PROFILE, source_shot_limit=None)
                    for verify in (
                        lambda: storyboard_check(over['storyboard'], over),
                        lambda: build_production_plan(over['storyboard'], PROFILE),
                        lambda: validate_production_plan(legacy, over['storyboard'], PROFILE),
                    ):
                        with self.assertRaisesRegex(FlowError, rf'S001.*{duration}.*30000'):
                            verify()

    def test_legacy_frozen_config_does_not_reclassify_accepted_shot_duration(self):
        config = load_production_bundle(ROOT/'config/production.codex.yaml')
        self.assertEqual(config['production'].pop('source_shot_max_duration_ms'), SOURCE_SHOT_MAX_DURATION_MS)
        original = synthetic_inputs(45000)
        original['storyboard']['items'][0]['generation_mode'] = 'continuous_take'
        check_artifact(original['storyboard'], 'storyboard', original, config)
        plan = build_production_plan(original['storyboard'], PROFILE, source_shot_limit=None)
        self.assertEqual(plan['segments'][0]['generation_duration_ms'], 45000)
        new = deepcopy(config)
        new['production']['source_shot_max_duration_ms'] = SOURCE_SHOT_MAX_DURATION_MS
        with self.assertRaisesRegex(FlowError, 'S001.*45000.*30000'):
            check_artifact(original['storyboard'], 'storyboard', original, new)

    def test_scope_requires_real_choices_and_accepts_only_declared_times(self):
        original = synthetic_inputs(30000)
        config = load_production_bundle(ROOT/'config/production.codex.yaml')
        template = build_candidate_template({
            'schema_version': '0.2.0', 'artifact_type': 'storyboard', 'task_id': 'fixture',
            'inputs': original, 'production': config,
        })
        self.assertEqual(template['frame_rule_scope'], {'brief': {'0': None, '1': None}, 'style': {'LIGHT': None}})
        self.assertIsNone(template['items'][0]['duration_ms'])  # 32-second scene, not a 32-second shot.
        original['storyboard']['frame_rule_scope'] = template['frame_rule_scope']
        with self.assertRaisesRegex(FlowError, 'frame_rule_scope'):
            check_artifact(original['storyboard'], 'storyboard', original, config)
        original['storyboard']['items'][0]['split_points_ms'] = [12000]
        original['storyboard']['frame_rule_scope'] = {
            'brief': {'0': ['S001'], '1': []}, 'style': {'LIGHT': {'S001': [0, 12000]}}}
        check_artifact(original['storyboard'], 'storyboard', original, config)
        for bad in ({'S002': [12000]}, {'S001': [6000]}, {'S001': [12000, 12000]},
                    {'S001': [False]}, {'S999': [0]}, {}, None):
            with self.subTest(scope=bad):
                original['storyboard']['frame_rule_scope']['style']['LIGHT'] = bad
                with self.assertRaisesRegex(FlowError, 'frame_rule_scope'):
                    frame_rules(original['storyboard'], original['brief'], original['style'], 'S001')

    def test_actual_0_and_12_second_source_packets_use_only_the_current_view(self):
        config = load_production_bundle(ROOT/'config/production.codex.yaml')
        config['platform']['modes']['reference']['max_duration_ms'] = 12000
        config['production']['target_segment_duration_ms'] = 12000
        art = synthetic_inputs(22000)
        # One narrative shot in this fixture; its video API requires two requests.
        sb = art['storyboard']
        sb['items'] = sb['items'][:1]
        sb['transition_edges'] = []
        sb['items'][0].update(
            duration_ms=24000, camera_position='孩子正对面，仅见手机壳',
            start_state='双拇指贴近屏面，屏朝孩子',
            split_points_ms=[12000], split_states={'12000': '同一手机未换手，肩后角度已到位'},
            split_camera_positions={'12000': '孩子右侧过肩，能见屏面'})
        art['brief']['constraints'] = ['无边框', '12秒才在物件上读到「恢复」', '无配乐，交给声音轨']
        sb['frame_rule_scope'] = {'brief': {'0': 'all', '1': {'S001': [12000]}, '2': []},
                                  'style': {'LIGHT': ['S001']}}
        binding = sb['items'][0]['asset_bindings'][-1]
        binding.update(view_sensitive=True, first_frame_view='back',
                       split_visibility={'12000': {'visible': True, 'view': 'front'}})
        art['assets'] = fixtures.f01_artifacts()['assets']
        art['edit_sound'] = fixtures.f01_artifacts()['edit_sound']
        art['edit_sound']['items'] = art['edit_sound']['items'][:1]
        art['assets']['items'] = art['assets']['items'][:3]
        for asset in art['assets']['items']:
            asset['shot_ids'] = asset['states'][0]['shot_ids'] = ['S001']
        prop = art['assets']['items'][-1]
        prop['media_requirements'].append(dict(prop['media_requirements'][0], view='back',
                                               reference_key='PROP001.default.back'))
        check_artifact(sb, 'storyboard', {k:v for k,v in art.items() if k != 'assets'}, config)
        invalid = deepcopy(sb)
        invalid['items'][0]['split_camera_positions'] = {'9000': '未批准的机位'}
        with self.assertRaisesRegex(FlowError, 'split_camera_positions.*undeclared'):
            check_artifact(invalid, 'storyboard', {k:v for k,v in art.items() if k != 'assets'}, config)
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)

            def row(key, kind):
                path = run / (key + '.png')
                Image.new('RGB', (2, 2), (75, 80, 85)).save(path)
                return dict(item=key, reference_key=key, file=path.name, sha256=digest(path),
                            canonical_name=key, kind=kind, revision=1)

            art['asset_media'] = {'items': [
                row(req['reference_key'], a['kind']) for a in art['assets']['items']
                for req in a['media_requirements']]}
            plan = art['production_plan'] = plan_from_inputs(art, config)
            check_artifact(plan, 'production_plan', art, config)
            segments = plan['segments']
            self.assertEqual([(s['shot_id'], s['source_start_ms'], s['source_end_ms'])
                              for v in segments for s in v['source_spans']],
                             [('S001', 0, 12000), ('S001', 12000, 24000)])
            art['board_media'] = {'items': [row(b['board_id'], 'board') for b in plan['boards']]}
            for i, expected in enumerate(('back', 'front')):
                opening, refs = slice_packet({'fanout': {'mode': 'per_board'}, 'inputs': list(art)},
                                              plan['boards'][i], art, run, config)
                visible, = opening['storyboard']['items']
                pos = ['孩子正对面，仅见手机壳', '孩子右侧过肩，能见屏面'][i]
                state = ['双拇指贴近屏面，屏朝孩子', '同一手机未换手，肩后角度已到位'][i]
                self.assertEqual(visible['camera_position'], pos)
                self.assertEqual(visible['start_state'], state)
                self.assertEqual({r['reference_key'] for r in refs if r['asset_kind'] == 'prop'},
                                 {'PROP001.default.' + expected})
                self.assertEqual(opening['brief']['constraints'],
                                 ['无边框'] if i == 0 else ['无边框', '12秒才在物件上读到「恢复」'])
                self.assertNotIn('无配乐', str(opening))
                if i == 0:
                    self.assertNotIn('恢复', str(opening))
                    self.assertNotIn('过肩', str(opening))
                _, video_refs = slice_packet({'fanout': {'mode': 'per_segment'}, 'inputs': list(art)},
                                              {'segment': segments[i]}, art, run, config)
                self.assertEqual(video_refs[0]['camera_position'], pos)

    def test_new_production_cli_rejects_30001_and_accepts_30000(self):
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp)
            run = temp/'run'
            data = synthetic_inputs(30000)
            source = temp/'brief.json'
            write(source, data['brief'])
            cli('init', run, '--brief', source, '--mode', 'production')
            self.assertEqual(read(run/'standard/production.json')['production']['source_shot_max_duration_ms'], 30000)
            # Exercise the real CLI with ordinary synthetic author/reviewer submissions.
            case = fixtures.V02PipelineTests()
            case.run = run
            for stage in ('story', 'story_review', 'style', 'style_review'):
                packet = cli('dispatch', run, stage)
                cli('bind', run, packet['task_id'], 'fixture-' + packet['task_id'])
                candidate = case.review_candidate(packet) if packet['review_target'] else data[stage]
                case.put(packet, candidate)
                cli('submit', run, packet['task_id'])
                if cli('status', run)['stages'][stage]['status'] == 'awaiting_approval':
                    cli('approve', run, stage, '--actor', 'synthetic-test',
                        '--reason', 'Offline protocol test; no live creative approval')
            packet = cli('dispatch', run, 'storyboard')
            cli('bind', run, packet['task_id'], 'fixture-storyboard-writer')
            bad = synthetic_inputs(30001, 1999)['storyboard']  # Same accepted 32-second brief.
            case.put(packet, bad)
            rejected = cli('verify-candidate', run, packet['task_id'], ok=False)
            self.assertRegex(rejected['reason'], r'S001.*30001.*30000')
            case.put(packet, data['storyboard'])
            self.assertEqual(cli('verify-candidate', run, packet['task_id'])['status'], 'ok')
            cli('submit', run, packet['task_id'])


if __name__ == '__main__':
    unittest.main()
