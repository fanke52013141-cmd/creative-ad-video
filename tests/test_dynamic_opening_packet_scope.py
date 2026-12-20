"""The still artist sees opening inputs, not the video writer's future state.

Exercises engine.dispatch through the offline synthetic flow. These checks assert
which inputs a worker receives; they do not claim to inspect generated art.
"""
from pathlib import Path
import tempfile
import unittest

from tests.test_dynamic_workflow import run_fixture


class DynamicOpeningPacketScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        case, _ = run_fixture(Path(temp.name))
        cls.frames = [p for p in case.packets if p['stage'] == 'board_media']
        cls.videos = [p for p in case.packets if p['stage'] == 'video_prompts']

    def test_each_opening_has_visible_identity_and_space_but_no_later_prop_image(self):
        self.assertEqual(len(self.frames), 12)
        for packet in self.frames:
            shot, = packet['inputs']['storyboard']['items']
            index = 1 if int(shot['id'][1:]) <= 6 else 2
            expected = {f'CHAR{index:03d}.default.front', f'SCENE{index:03d}.default.front'}
            with self.subTest(shot=shot['id']):
                self.assertEqual({r['reference_key'] for r in packet['fanout']['references']}, expected)
                self.assertEqual({r['reference_key'] for r in packet['inputs']['asset_media']['items']},
                                 expected)
                self.assertEqual(set(packet['fanout']['spec']['reference_keys']), expected)
                self.assertEqual(set(packet['fanout']['spec']['panels'][0]['reference_keys']), expected)
                self.assertTrue(all(not a['id'].startswith('PROP') for a in packet['inputs']['assets']['items']))

    def test_single_frame_does_not_receive_other_shots_or_segment_last_pose(self):
        for packet in self.frames:
            shot, = packet['inputs']['storyboard']['items']
            read_plan = packet['inputs']['production_plan']
            with self.subTest(shot=shot['id']):
                for segment in read_plan.get('segments', []):
                    self.assertTrue(all(span['shot_id'] == shot['id']
                                        for span in segment.get('source_spans', [])))
                    for key in ('continuity_in', 'continuity_out'):
                        self.assertIn((segment.get(key) or {}).get('shot_id'), (None, shot['id']))

    def test_video_writer_still_gets_ordered_frames_and_one_late_prop_reference(self):
        self.assertEqual(len(self.videos), 2)
        for index, packet in enumerate(self.videos, 1):
            refs = packet['fanout']['references']
            spec = packet['fanout']['spec']['segment']
            with self.subTest(video=spec['video_id']):
                self.assertEqual([r.get('shot_id') for r in refs[:-1]],
                                 [s['shot_id'] for s in spec['source_spans']])
                self.assertEqual(len(refs[:-1]), 6)
                self.assertEqual(refs[-1]['reference_key'], f'PROP{index:03d}.default.front')
                self.assertEqual(refs[-1]['planned_slot'], 7)

    def test_phone_back_reference_is_kept_without_screen_reference(self):
        def configure(case):
            prop = next(a for a in case.fixtures['assets']['items'] if a['id'] == 'PROP001')
            prop['display_name'] = '手机'
            prop['shot_ids'] = prop['states'][0]['shot_ids'] = ['S001']
            prop['media_requirements'].append(dict(prop['media_requirements'][0],
                                                    view='back', reference_key='PROP001.default.back'))
            shot = case.fixtures['storyboard']['items'][0]
            shot['start_state'] = '孩子低头，手机背壳朝镜头'
            shot['action'] = '镜内后段主动转动手机，显示屏幕'
            shot['end_state'] = '屏幕已经转给同桌看'
            binding = next(b for b in shot['asset_bindings'] if b['asset_id'] == prop['id'])
            binding.update(visible_in_first_frame=True, first_frame_view='back',
                           supplemental_view='front', start_state='背壳朝相机')
            for other in case.fixtures['storyboard']['items'][1:]:
                other['asset_bindings'][:] = [b for b in other['asset_bindings'] if b['asset_id'] != 'PROP001']
        with tempfile.TemporaryDirectory() as temp:
            case, _ = run_fixture(Path(temp), configure)
            packet = next(p for p in case.packets if p['stage'] == 'board_media')
            visible = {r['reference_key'] for r in packet['fanout']['references']}
            self.assertIn('PROP001.default.back', visible)
            self.assertNotIn('PROP001.default.front', visible)
            self.assertNotIn('后段主动转动手机', str(packet['inputs']))
            self.assertNotIn('已经转给同桌看', str(packet['inputs']))
            video = next(p for p in case.packets if p['stage'] == 'video_prompts')
            refs = {r['reference_key'] for r in video['fanout']['references']}
            self.assertIn('PROP001.default.front', refs)
            self.assertNotIn('PROP001.default.back', refs)
