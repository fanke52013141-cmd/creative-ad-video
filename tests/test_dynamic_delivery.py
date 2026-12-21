"""Dynamic-production packages remain portable without user-facing mapping files."""
import copy
import json
from pathlib import PurePosixPath
import unittest
from unittest.mock import patch

from tests import test_delivery_v02 as legacy_delivery
from video_flow.contracts import FlowError
from video_flow.delivery import export_production_package
from video_flow.delivery_validation import MANIFEST_PATH, file_hash, verify_package


class DynamicDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture_owner = legacy_delivery.DeliveryTests(methodName='runTest')
        self.fixture_owner.setUp()
        self.addCleanup(self.fixture_owner.doCleanups)
        self.root = self.fixture_owner.root
        self.run = self.fixture_owner.run
        self.output = self.fixture_owner.output
        self.artifacts = self.fixture_owner.artifacts
        self.config = self.fixture_owner.config
        self.config['prompt_style'] = 'dynamic'
        self._make_dynamic_fixture()

    def image(self, *args, **kwargs):
        return self.fixture_owner.image(*args, **kwargs)

    def export(self):
        return export_production_package(self.run, self.artifacts, self.output, self.config)

    def manifest(self):
        return json.loads((self.output / MANIFEST_PATH).read_text(encoding='utf-8'))

    def _make_dynamic_fixture(self):
        plan = self.artifacts['production_plan']
        media = self.artifacts['asset_media']['items']
        for shot in self.artifacts['storyboard']['items']:
            character_id = 'CHAR001' if shot['scene_id'] == 'SC001' else 'CHAR002'
            shot['asset_bindings'] = [{'asset_id': character_id, 'state_id': 'default'}]
        board_rows, boards = [], []
        prompts = []
        for segment in plan['segments']:
            video_id = segment['video_id']
            declarations, refs = [], []
            for index, span in enumerate(segment['source_spans'], 1):
                board_id = f'{video_id}-F{index:02d}'
                row = self.image(board_id, board_id + '_首帧_r001')
                board_rows.append(row)
                boards.append({
                    'board_id': board_id, 'video_id': video_id, 'kind': 'single_frame',
                    'layout': 'first_frame', 'reading_order': [board_id + '-P'],
                    'panels': [{'panel_id': board_id + '-P', 'span_id': span['span_id'],
                                'source_time_ms': span['source_start_ms'], 'frame_role': 'first_frame'}],
                    'reference_keys': [],
                })
                refs.append({
                    'reference_key': board_id, 'canonical_name': row['canonical_name'],
                    'file': row['file'], 'sha256': row['sha256'], 'planned_slot': index,
                    'role': 'storyboard_first_frame', 'asset_kind': 'board',
                })
                declarations.append({
                    'shot_id': span['shot_id'], 'reference_key': board_id,
                    'planned_slot': index, 'canonical_name': row['canonical_name'],
                })
            character = media[0 if video_id in ('V001', 'V002') else 1]
            slot = len(refs) + 1
            refs.append({
                'reference_key': character['reference_key'], 'canonical_name': character['canonical_name'],
                'file': character['file'], 'sha256': character['sha256'], 'planned_slot': slot,
                'role': 'character_identity', 'asset_kind': 'character',
                'asset_id': character['asset_id'], 'display_name': '甲' if slot == 4 else '乙',
            })
            first = '，'.join(f'分镜{index}@图片{index}' for index in range(1, 4))
            second = f'{refs[-1]["display_name"]}@图片{slot}'
            body = '\n'.join(f"【{r['local_start_ms']/1000:g}–{r['local_end_ms']/1000:g}秒｜分镜{i}｜中景·平视·固定】人物连续行动。"
                             for i, r in enumerate(segment['timeline'], 1))
            prompts.append({
                'item': 'PROMPT-' + video_id, 'video_id': video_id,
                'duration_ms': segment['generation_duration_ms'], 'mode': 'reference',
                'timeline': copy.deepcopy(segment['timeline']), 'references': refs,
                'storyboard_declarations': declarations,
                'prompt': first + '\n' + second + '\n\n' + body,
            })
            segment['character_ids'] = [character['asset_id']]
            segment['generation_style'] = 'multi_shot'
        plan['boards'] = boards
        self.artifacts['board_media']['items'] = board_rows
        self.artifacts['video_prompts']['items'] = prompts

    def test_derived_quad_is_portable_and_rechecked(self):
        from video_flow import quad
        self.config['segment_layout'] = quad.LAYOUT
        self.export()
        manifest = self.manifest()
        page = self.output / quad.PATH
        html = page.read_text(encoding='utf-8-sig')
        self.assertEqual(html.count('<article '), len(manifest['segments']))
        self.assertEqual(html.count('<img '), len(manifest['boards']))
        self.assertTrue(verify_package(self.output)['passed'])
        page.write_text(html.replace('00:00', '09:00'), encoding='utf-8')
        rec = next(f for f in manifest['files'] if f['role'] == quad.ROLE)
        rec.update(size=page.stat().st_size, sha256=file_hash(page))
        (self.output / MANIFEST_PATH).write_text(json.dumps(manifest), encoding='utf-8')
        with self.assertRaisesRegex(FlowError, 'overview differs'):
            verify_package(self.output)

    def test_dynamic_package_uses_only_prompt_and_media_in_each_segment(self):
        result = self.export()
        self.assertTrue(result['validation']['passed'])
        manifest = self.manifest()
        self.assertEqual(manifest['prompt_style'], 'dynamic')
        self.assertFalse(any(row['role'] == 'reference_mapping' for row in manifest['files']))
        for segment in manifest['segments']:
            self.assertNotIn('mapping_path', segment)
            folder = self.output / '分镜板' / segment['video_id']
            names = {entry.name for entry in folder.iterdir()}
            self.assertNotIn(segment['video_id'] + '_参考图映射.txt', names)
            self.assertIn(segment['video_id'] + '_视频提示词.txt', names)
            prompt = (self.output / segment['prompt_path']).read_text(encoding='utf-8-sig')
            self.assertTrue(prompt.startswith('分镜1@图片1，分镜2@图片2，分镜3@图片3'))
            self.assertNotIn('@图片', prompt.partition('\n\n')[2])
            self.assertTrue(verify_package(self.output)['passed'])
            self.assertTrue(all(PurePosixPath(ref['path']).parent.as_posix() ==
                                f'分镜板/{segment["video_id"]}' for ref in segment['references']))

    def test_dynamic_package_rejects_body_reference_and_missing_declaration(self):
        self.export()
        manifest = self.manifest()
        segment = manifest['segments'][0]
        prompt = self.output / segment['prompt_path']
        prompt.write_text(prompt.read_text(encoding='utf-8-sig') + '@图片1', encoding='utf-8-sig')
        manifest['files'] = [row for row in manifest['files'] if row['path'] != segment['prompt_path']]
        manifest['files'].append({
            'path': segment['prompt_path'], 'role': 'video_prompt',
            'size': prompt.stat().st_size, 'sha256': file_hash(prompt),
        })
        (self.output / MANIFEST_PATH).write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        with self.assertRaisesRegex(FlowError, 'repeats image'):
            verify_package(self.output)

    def test_dynamic_package_declares_audio_once_and_keeps_inline_dialogue(self):
        source = self.run / 'media' / 'voice.mp3'
        source.write_bytes(b'ID3 synthetic voice payload')
        first_prompt = self.artifacts['video_prompts']['items'][0]
        first_prompt['prompt'] += ' 他压低声音说“原文台词。”'
        self.artifacts['voice_handoff'] = {
            'schema_version': '0.2.0', 'type': 'voice_handoff',
            'voices': [{
                'voice_id': 'VOICE001', 'speaker_id': 'CHAR001', 'character_id': 'CHAR001',
                'canonical_name': 'VOICE001_CHAR001_声音参考', 'source_name': '声音.mp3',
                'file': 'media/voice.mp3', 'sha256': file_hash(source), 'duration_ms': 3000,
                'format': 'mp3', 'role': '角色声音参考',
            }],
            'cues': [{
                'cue_id': 'DX-001', 'speaker_id': 'CHAR001', 'voice_id': 'VOICE001',
                'text': '原文台词。', 'video_ids': ['V001'],
            }],
        }
        with patch('video_flow.delivery.inspect_audio', return_value={'duration_ms': 3000, 'format': 'mp3'}), \
             patch('video_flow.delivery_validation.inspect_audio', return_value={'duration_ms': 3000, 'format': 'mp3'}):
            self.export()
            self.assertTrue(verify_package(self.output)['passed'])
        manifest = self.manifest()
        segment = manifest['segments'][0]
        prompt = (self.output / segment['prompt_path']).read_text(encoding='utf-8-sig')
        header, _, body = prompt.partition('\n\n')
        self.assertIn('CHAR001@声音1', header)
        self.assertIn('“原文台词。”', body)
        self.assertNotIn('[说话人：CHAR001]', body)
        self.assertNotIn('参考图映射', '\n'.join(entry.name for entry in (self.output / '分镜板' / 'V001').iterdir()))
