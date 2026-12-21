"""Offline acceptance for reviewed dialogue and sound with no voice-provider call."""
from pathlib import Path
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch

import yaml

from tests import test_cli_import_acceptance as harness
from tests.test_cli_entry_modes import ROOT, cli
from video_flow.contracts import FlowError
from video_flow.delivery_cues import FIELD, PROTOCOL, POST_PATH, SOURCE_PATH, check_prompt, locked_cues, snapshot

WORDS = '机关合拢以后再离开。'
SOUND = '门外脚步停在门槛边。'
POST = '下一房间旧钟报时。'
base_artifacts = harness.fixtures.f01_artifacts
base_writer = harness.dynamic_candidate


def artifacts():
    values = base_artifacts()
    for idx, speaker in enumerate(('妈妈', '孩子')):
        values['story']['items'][idx]['dialogue'] = [
            dict(speaker_id=speaker, text=WORDS, delivery_note='平静')
        ]
        values['edit_sound']['items'][idx*6]['dialogue_cues'] = [{'dialogue_index': 1}]
    values['edit_sound']['items'][0]['sound_cues'] = [
        {'text': SOUND, 'delivery': 'native', 'source_time_ms': 800}
    ]
    values['edit_sound']['items'][1]['sound_cues'] = [
        {'text': POST, 'delivery': 'post', 'source_time_ms': 1000}
    ]
    return values


def writer(packet):
    out = base_writer(packet)
    speaker = '妈妈' if out['video_id'] == 'V001' else '孩子'
    out['timeline'][0]['action'] = f'{speaker}轻声说：“{WORDS}”'
    out['timeline'][2]['action'] = '他轻轻把手放下。'
    return out


class LockedDeliveryEvidence(unittest.TestCase):
    def test_source_ordinals_exact_coverage_and_no_ambiguous_span(self):
        values = artifacts()
        source = snapshot(values['story'], values['edit_sound'])
        shots = values['storyboard']['items']
        self.assertEqual(4, len(locked_cues(source, shots)))
        source['edits'][6].pop('dialogue_cues')
        with self.assertRaisesRegex(FlowError, 'missing explicit'):
            locked_cues(source, shots)
        source = snapshot(values['story'], values['edit_sound'])
        with self.assertRaisesRegex(FlowError, 'requires a source_time_ms'):
            locked_cues(source, shots, [{'video_id': 'V001', 'timeline': [
                {'span_id': 'SP1', 'local_start_ms': 0}, {'span_id': 'SP2', 'local_start_ms': 1000}],
                'source_spans': [{'shot_id': 'S001', 'span_id': 'SP1', 'source_start_ms': 0, 'source_end_ms': 1000},
                                 {'shot_id': 'S001', 'span_id': 'SP2', 'source_start_ms': 1000, 'source_end_ms': 2000}]}])

    def test_cli_checks_real_txt_without_voice_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            copied = base/'config'
            shutil.copytree(ROOT/'config', copied)
            profile = copied/'production.example.yaml'
            opts = yaml.safe_load(profile.read_text(encoding='utf-8'))
            opts[FIELD] = PROTOCOL
            profile.write_text(yaml.safe_dump(opts, allow_unicode=True), encoding='utf-8')

            def with_opt_in(*args, **kwargs):
                if args[0] == 'init':
                    args += ('--production-config', profile)
                return cli(*args, **kwargs)

            with patch.object(harness, 'cli', with_opt_in), \
                 patch.object(harness.fixtures, 'f01_artifacts', artifacts), \
                 patch.object(harness, 'dynamic_candidate', writer):
                receipt = harness.exercise_import_workflow(base)
            self.assertEqual(18, receipt['stages'])
            out = base/'verified-package'
            manifest = json.loads((out/'_校验'/'manifest.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(PROTOCOL, manifest[FIELD])
            self.assertTrue((out/SOURCE_PATH).is_file())
            self.assertEqual('not_provided', manifest['voice_reference_status'])
            self.assertEqual(4, receipt['package']['locked_cues_checked'])
            self.assertEqual(1, receipt['package']['approved_post_sounds_checked'])
            segment = manifest['segments'][0]
            first = (out/segment['prompt_path']).read_text(encoding='utf-8-sig')
            self.assertIn(f'妈妈轻声说：“{WORDS}”', first)
            self.assertIn('段内 0.8 秒，'+SOUND, first)
            self.assertNotIn(POST, first)
            self.assertIn(POST, (out/POST_PATH).read_text(encoding='utf-8-sig'))
            # Compare alternative creative drafts in memory, leaving the verified package untouched.
            for old, new, reason in [
                    ('妈妈轻声说', '客人轻声说', 'missing exact speaker'),
                    (SOUND, '脚步声听不见。', 'approved native sound missing')]:
                with self.subTest(reason=reason):
                    alternate = first.replace(old, new, 1)
                    self.assertNotEqual(first, alternate)
                    with self.assertRaisesRegex(FlowError, reason):
                        check_prompt(alternate, segment, segment['locked_cues'])


if __name__ == '__main__':
    unittest.main()
