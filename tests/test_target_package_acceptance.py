"""Offline same-source acceptance across Seedance, universal and Kling handoffs."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tests.test_cli_entry_modes import cli
from tests.test_transition_cli_acceptance import (
    IN_JOIN, IN_SHOT, INCOMING_SOUND, POST_JOIN, exercise_transition_acceptance,
)
from video_flow.contracts import FlowError
from video_flow.delivery_validation import MANIFEST_PATH, file_hash
from video_flow.storage import write
from video_flow.target_validation import verify_target_package
from video_flow.transition_routing import handoff_text
from video_flow.voice_handoff import inspect_audio


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg and ffprobe')
class TargetPackageAcceptance(unittest.TestCase):
    def test_same_accepted_run_targets_keep_direction_join_timing_references_and_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(exercise_transition_acceptance(base)['stages'], 18)
            original = json.loads((base/'verified-package'/MANIFEST_PATH).read_text(encoding='utf-8-sig'))
            run = base/'local-import-run'
            voice = run/'media/voice.mp3'
            # Real, decodable MP3 with offline sine fixture; not a recording or generated voice.
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=0.25', '-c:a', 'libmp3lame', str(voice)], check=True)
            first_clip = original['segments'][0]
            voice_cue_span = first_clip['source_spans'][2]['span_id']
            write(run/'artifacts/voice_handoff/1.json', {
                'schema_version': '0.2.0', 'type': 'voice_handoff',
                'voices': [dict(voice_id='VOICE001', speaker_id='妈妈', character_id='CHAR001',
                                canonical_name='VOICE001_妈妈_合成音',
                                file='media/voice.mp3', sha256=file_hash(voice), role='合成音色验证',
                                **inspect_audio(voice))],
                'cues': [dict(cue_id='DX001', voice_id='VOICE001', speaker_id='妈妈',
                              video_ids=[first_clip['video_id']], span_id=voice_cue_span, text='写完了吗？')],
            })
            source_path = base/'seedance'
            source = cli('package', run, '--format', 'external-production', '--target', 'seedance25',
                         '--out', source_path)['manifest']
            self.assertTrue(cli('verify-package', source_path)['passed'])
            for target in ('universal', 'kling'):
                with self.subTest(target=target):
                    out = base/target
                    result = cli('package', run, '--format', 'external-production',
                                 '--target', target, '--out', out)
                    man = result['manifest']
                    self.assertTrue(result['validation']['passed'])
                    self.assertEqual(target, result['validation']['target'])
                    self.assertEqual('unverified', man['external_result_status'])
                    self.assertEqual('pending', man['platform_binding_status'])
                    self.assertEqual(source['source_content_hashes'], man['source_content_hashes'])
                    self.assertEqual(source['transition_routes'], man['transition_routes'])
                    handoff_path = out/man['transition_handoff_path']
                    self.assertEqual(file_hash(source_path/source['transition_handoff_path']), file_hash(handoff_path))
                    approved_handoff = handoff_path.read_text(encoding='utf-8-sig').rstrip()
                    self.assertIn(INCOMING_SOUND, approved_handoff)
                    self.assertIn(POST_JOIN, approved_handoff)
                    self.assertEqual(handoff_text(source['transition_routes']).rstrip(), approved_handoff)
                    self.assertEqual(1, len(man['voice_references']))
                    all_prompts = []
                    for seg, reviewed in zip(man['segments'], source['segments'], strict=True):
                        for field in ('video_id', 'generation_duration_ms', 'timeline', 'source_spans', 'dialogue_cues'):
                            self.assertEqual(reviewed[field], seg[field])
                        self.assertEqual(
                            [(r['reference_key'], r['planned_slot'], r['sha256']) for r in reviewed['references']],
                            [(r['reference_key'], r['planned_slot'], r['sha256']) for r in seg['references']],
                        )
                        body = (out/seg['prompt_path']).read_text(encoding='utf-8-sig')
                        all_prompts.append(body)
                        self.assertIn('平视', body)
                        self.assertNotIn('@图片', body)
                        self.assertNotIn('@声音', body)
                        self.assertNotIn(POST_JOIN, body)
                        self.assertNotIn(INCOMING_SOUND, body)
                        self.assertNotIn('10 秒上限', body)
                    self.assertEqual(1, sum(body.count(IN_JOIN) for body in all_prompts))
                    self.assertEqual(1, sum(body.count(IN_SHOT) for body in all_prompts))
                    v = man['segments'][0]['voice_references'][0]
                    self.assertEqual(file_hash(voice), file_hash(out/v['path']))
                    self.assertEqual(file_hash(voice), file_hash(out/v['source_path']))
                    self.assertIn('妈妈', all_prompts[0])
                    self.assertIn('写完了吗？', all_prompts[0])
                    sound = (out/man['segments'][0]['audio_handoff_path']).read_text(encoding='utf-8-sig')
                    self.assertIn('说话人：妈妈｜声音参考1｜“写完了吗？”', sound)
                    self.assertIn('随动作同步，禁止旁白复述', sound)
                    # Move the self-contained package and use the public verifier.
                    moved = out.with_name(target+'-portable')
                    out.rename(moved)
                    self.assertTrue(cli('verify-package', moved)['passed'])
                    (moved/man['transition_handoff_path']).unlink()
                    with self.assertRaisesRegex(FlowError, 'target package file inventory mismatch'):
                        verify_target_package(moved)


class TargetLockedSoundAcceptance(unittest.TestCase):
    def test_locked_dialogue_native_sound_and_post_sound_are_preserved_once(self):
        from unittest.mock import patch
        import yaml
        from tests import test_cli_import_acceptance as harness
        from tests import test_locked_delivery_evidence as locked
        from tests.test_cli_entry_modes import ROOT
        from video_flow import delivery_cues

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base/'config'
            shutil.copytree(ROOT/'config', config)
            profile = config/'production.example.yaml'
            opts = yaml.safe_load(profile.read_text(encoding='utf-8'))
            opts[delivery_cues.FIELD] = delivery_cues.PROTOCOL
            profile.write_text(yaml.safe_dump(opts, allow_unicode=True), encoding='utf-8')

            def with_opt_in(*args, **kwargs):
                if args[0] == 'init':
                    args += ('--production-config', profile)
                return cli(*args, **kwargs)

            with patch.object(harness, 'cli', with_opt_in), \
                 patch.object(harness.fixtures, 'f01_artifacts', locked.artifacts), \
                 patch.object(harness, 'dynamic_candidate', locked.writer):
                harness.exercise_import_workflow(base)
            source = base/'verified-package'
            for target in ('universal', 'kling'):
                with self.subTest(target=target):
                    out = base/target
                    man = cli('package', base/'local-import-run', '--format', 'external-production',
                              '--target', target, '--out', out)['manifest']
                    report = cli('verify-package', out)
                    self.assertEqual(4, report['locked_cues_checked'])
                    self.assertEqual(1, report['approved_post_sounds_checked'])
                    for path in (delivery_cues.SOURCE_PATH, delivery_cues.POST_PATH):
                        self.assertEqual(file_hash(source/path), file_hash(out/path))
                    prompt = (out/man['segments'][0]['prompt_path']).read_text(encoding='utf-8-sig')
                    self.assertIn('妈妈轻声说：“'+locked.WORDS+'”', prompt)
                    self.assertEqual(1, prompt.count(locked.SOUND))
                    self.assertNotIn(locked.POST, prompt)
                    sound_hand = (out/man['segments'][0]['audio_handoff_path']).read_text(encoding='utf-8-sig')
                    self.assertNotIn(locked.POST, sound_hand)
