"""Exercise the review board using actual CLI calls and synthetic local media."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import yaml

from tests import test_v02_pipeline
from video_flow import engine
from video_flow.production_runtime import plan_from_inputs

ROOT = Path(__file__).resolve().parents[1]


class PreviewSpanCardTests(unittest.TestCase):
    def preview(self, run):
        result = subprocess.run([sys.executable, '-m', 'video_flow', 'preview', str(run)],
                                cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return Path(json.loads(result.stdout)['preview_html']).read_text(encoding='utf-8')

    def cards(self, html):
        return re.split(r'(?=<div class="card shot-card span-card")', html)[1:]

    def first_board(self, case):
        packet = case.dispatch('board_media', 'SB001')
        case.put(packet, case.media_candidate(packet))
        engine.submit(case.run, packet['task_id'])

    def test_scoped_12s_cut_has_own_state_view_and_missing_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = test_v02_pipeline.V02PipelineTests()
            base = Path(tmp)
            case.prepare(base, dynamic=True)
            config = case.config / 'production.yaml'
            production = yaml.safe_load(config.read_text(encoding='utf-8'))
            production.update(frame_contract='scoped_v1', target_segment_duration_ms=12000)
            config.write_text(yaml.safe_dump(production), encoding='utf-8')
            config_modes = case.config / 'platform.yaml'
            platform = yaml.safe_load(config_modes.read_text(encoding='utf-8'))
            platform['modes']['reference']['max_duration_ms'] = 12000
            config_modes.write_text(yaml.safe_dump(platform), encoding='utf-8')
            case.brief['duration_seconds'] = 46
            case.run = base / 'scoped-run'
            engine.initialize(case.run, case.brief, 'automatic', root=case.root, media=True,
                              production_config=config)
            case.fixtures['story']['items'][0]['duration_ms'] = 34000
            board = case.fixtures['storyboard']
            board['frame_rule_scope'] = {
                'brief': {str(i): 'all' for i, _ in enumerate(case.brief.get('constraints', []))},
                'style': {'LIGHT': 'all'},
            }
            for shot in board['items']:
                for bind in shot['asset_bindings']:
                    bind['visible_in_first_frame'] = not bind['asset_id'].startswith('PROP')
            shot = board['items'][0]
            shot.update(duration_ms=24000, split_points_ms=[12000],
                        start_state='封套背面朝相机', split_states={'12000': '封套正面露出标签'})
            prop_bind = next(b for b in shot['asset_bindings'] if b['asset_id'] == 'PROP001')
            prop_bind.update(visible_in_first_frame=True, first_frame_view='back',
                             supplemental_view='front', split_visibility={'12000': {'visible': True, 'view': 'front'}})
            prop = next(row for row in case.fixtures['assets']['items'] if row['id'] == 'PROP001')
            prop['media_requirements'].append(dict(prop['media_requirements'][0],
                                                  view='back', reference_key='PROP001.default.back'))
            case.plan_candidate = lambda packet: plan_from_inputs(packet['inputs'], packet['production'])

            case.advance(stop_before='production_plan')
            overview = self.preview(case.run)
            self.assertIn('分镜与逐镜首帧（12 镜', overview)
            self.assertEqual(self.cards(overview), [])

            case.advance(stop_before='board_media')
            self.first_board(case)
            partial = self.cards(self.preview(case.run))
            self.assertEqual(len(partial), 13)
            self.assertIn('data-source-start-ms="0" data-source-end-ms="12000"', partial[0])
            self.assertIn('镜内 0s–12s', partial[0])
            self.assertIn('V001 / SB001', partial[0])
            self.assertIn('封套背面朝相机', partial[0])
            self.assertIn('PROP001.default · back', partial[0])
            self.assertIn('<img src=', partial[0])
            self.assertNotIn('封套正面露出标签', partial[0])
            self.assertIn('data-source-start-ms="12000" data-source-end-ms="24000"', partial[1])
            self.assertIn('镜内 12s–24s', partial[1])
            self.assertIn('V002 / SB002', partial[1])
            self.assertIn('封套正面露出标签', partial[1])
            self.assertIn('PROP001.default · front', partial[1])
            self.assertIn('待生成：SB002 · 首帧', partial[1])
            self.assertNotIn('封套背面朝相机', partial[1])
            self.assertNotIn('PROP001.default · back', partial[1])
            self.assertNotIn('<img src=', partial[1])

            case.advance(stop_before='video_prompts')
            reviewed = self.cards(self.preview(case.run))
            self.assertIn('alt="SB002 首帧"', reviewed[1])
            self.assertIn('SB002 审核观察：', reviewed[1])
            self.assertNotIn('待生成：SB002', reviewed[1])

    def test_legacy_v02_panel_sheet_is_not_claimed_as_independent_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = test_v02_pipeline.V02PipelineTests()
            case.prepare(Path(tmp))
            case.advance(stop_before='board_media')
            self.first_board(case)
            cards = self.cards(self.preview(case.run))
            self.assertEqual(len(cards), 12)
            for card in cards[:3]:
                self.assertIn('alt="SB001 整板（非本切片独立首帧）"', card)
            self.assertIn('待生成：SB002 · 整板', cards[3])


if __name__ == '__main__':
    unittest.main()
