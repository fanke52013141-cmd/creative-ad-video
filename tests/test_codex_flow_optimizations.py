"""End-to-end verification of the Codex-focused Video Flow optimizations.

Covers:
- --mode codex (hybrid media mode, codex_native provider, standard preset, cover image_fit)
- general video routing (anime/serial -> script-general with generic capability_tier)
- next, verify-candidate, complete (one-step bind + auto-receipt + submit)
- prepare-media with non-exact source resolution auto-normalized to target PNG + reference_images handoff
- hybrid import-media + Codex image generation in the same run
- auto-plan deterministic planning + mechanical review under standard preset
- inherit-assets across serial episodes
- preview HTML board without polluting audit()
- multi-target package export (seedance25, universal, kling)
"""
from pathlib import Path
import json
import tempfile
import unittest

from PIL import Image

from tests.test_cli_entry_modes import cli
from tests.test_dynamic_workflow import dynamic_candidate
from tests import test_v02_pipeline as fixtures
from video_flow.storage import write


def _anime_serial_brief(path: Path) -> Path:
    data = {
        'title': '星穹短剧第一集',
        'goal': 'entertainment',
        'narrative_form': 'serial',
        'distribution': 'horizontal',
        'duration_seconds': 24,
        'episode_count': 6,
        'production_mode': 'generative',
        'style': 'anime',
        'constraints': ['动漫风格测试；人物与道具保持连贯', '离线测试，不调用外部视频平台'],
        'facts': [],
    }
    write(path, data)
    return path


def _dynamic_fixtures():
    fx = fixtures.f01_artifacts()
    fx['style']['items'].append({
        'id': 'SECOND_LIGHT', 'axis': 'lighting',
        'rule': 'Only the seventh shot introduces amber bounce',
        'story_reason': 'A shot-local reveal',
    })
    fx['storyboard']['frame_rule_scope'] = {
        'brief': {'0': 'all', '1': []},
        'style': {'LIGHT': 'all', 'SECOND_LIGHT': ['S007']},
    }
    for shot in fx['storyboard']['items']:
        shot.update(shot_size='中景', camera_position='平视')
        for binding in shot['asset_bindings']:
            binding['visible_in_first_frame'] = not binding['asset_id'].startswith('PROP')
    for asset in fx['assets']['items']:
        if asset['kind'] == 'prop':
            asset['display_name'] = '铅笔'
    return fx


class CodexFlowOptimizationTests(unittest.TestCase):
    def test_end_to_end_codex_mode_hybrid_media_auto_plan_preview_targets_and_inherit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            brief_path = _anime_serial_brief(base / 'brief.json')
            run = base / 'ep01-codex'

            # 1. Init with --mode codex on anime + serial brief -> routes to script-general
            created = cli('init', run, '--brief', brief_path, '--mode', 'codex')
            self.assertEqual(created['route']['writer'], 'script-general')
            self.assertEqual(created['route']['capability_tier'], 'generic')
            self.assertEqual(created['entry']['mode'], 'codex')
            self.assertEqual(created['entry']['media_mode'], 'hybrid')
            self.assertEqual(created['entry']['image_fit'], 'cover')
            self.assertEqual(created['entry']['workflow_preset'], 'standard')

            pre = cli('preflight', run)
            self.assertEqual(pre['status'], 'ready')
            self.assertEqual(pre['provider_execution_mode'], 'codex_native')

            scene = fixtures.V02PipelineTests()
            scene.run = run
            scene.fixtures = _dynamic_fixtures()

            raw_media_dir = base / 'codex-raw-images'
            raw_media_dir.mkdir()

            def write_candidate_only(packet, payload):
                body = dict(payload, task_id=packet['task_id'], schema_version='0.2.0')
                write(Path(packet['output_root']) / 'candidate.json', body)

            approvals = []
            used_auto_plan = False
            imported_once = False
            codex_generated_count = 0
            saw_board_reference_images = False

            for step in range(120):
                guide = cli('next', run)
                if guide['action'] == 'ready_to_package':
                    break
                if guide['action'] == 'awaiting_approval':
                    # Generate visual HTML review board before approving
                    prev = cli('preview', run)
                    self.assertEqual(prev['status'], 'ok')
                    self.assertTrue(Path(prev['preview_html']).is_file())
                    for gate in guide['awaiting_approval']:
                        cli('approve', run, gate['stage'], '--actor', 'USER',
                            '--reason', f"Approved {gate['stage']} after inspecting preview board")
                        approvals.append(gate['stage'])
                    continue

                self.assertEqual(guide['action'], 'dispatch', guide)
                batch = guide['dispatchable']
                self.assertTrue(batch)
                # Concurrency limit from production.codex.yaml (max_concurrent_media: 2)
                media_items_in_batch = [b for b in batch if b.get('stage') in ('asset_media', 'board_media')]
                self.assertLessEqual(len(media_items_in_batch), 2)

                entry = batch[0]
                stage = entry['stage']
                item = entry.get('item')

                # Use auto-plan on production_plan!
                if stage == 'production_plan' and entry.get('auto_plan_command'):
                    res = cli('auto-plan', run)
                    self.assertEqual(res['auto_plan']['segments'], 2)
                    self.assertIsNotNone(res['auto_plan']['review_task_id'])
                    used_auto_plan = True
                    continue

                # Hybrid media: import the very first asset_media item via JPEG (tests image_fit cover on import too!)
                if stage == 'asset_media' and not imported_once:
                    jpg_path = raw_media_dir / 'imported_char.jpg'
                    Image.new('RGB', (1200, 1600), (90, 120, 160)).save(jpg_path, format='JPEG')
                    imp = cli('import-media', run, '--stage', 'asset_media', '--reference-key', item, '--file', jpg_path)
                    self.assertIn('import_operation', imp)
                    imported_once = True
                    continue

                packet = cli('dispatch', run, stage, *([item] if item else []))
                task_id = packet['task_id']

                if stage in ('asset_media', 'board_media'):
                    if stage == 'board_media' and packet['fanout'].get('reference_images'):
                        saw_board_reference_images = True
                        for ref in packet['fanout']['reference_images']:
                            self.assertTrue(Path(ref['absolute_path']).is_file())
                    # Simulate Codex generating a non-exact aspect/size PNG (e.g. 1536x1024 for 1280x720)
                    raw_img = raw_media_dir / f'{stage}-{codex_generated_count}.png'
                    raw_size = (1024, 1536) if stage == 'asset_media' else (1536, 1024)
                    Image.new('RGB', raw_size, (60 + codex_generated_count, 90, 130)).save(raw_img, format='PNG')
                    prep = cli('prepare-media', run, task_id, '--source', raw_img,
                               '--prompt', f'Codex generated visual for {item}', '--model', 'gpt-image-1')
                    self.assertEqual(prep['status'], 'ok')
                    codex_generated_count += 1
                    cli('complete', run, task_id, '--agent-id', f'codex-artist-{task_id}')
                    continue

                if packet['review_target']:
                    cand = scene.review_candidate(packet)
                    write_candidate_only(packet, cand)
                    # Role isolation: author ID must be rejected by complete()!
                    bad = cli('complete', run, task_id, '--agent-id', 'codex-writer-shared', ok=False)
                    if 'codex-writer-shared' in str(bad):
                        pass
                    self.assertEqual(cli('verify-candidate', run, task_id)['status'], 'ok')
                    cli('complete', run, task_id, '--agent-id', f'codex-reviewer-{task_id}')
                elif stage == 'video_prompts':
                    cand = dynamic_candidate(packet)
                    write_candidate_only(packet, cand)
                    self.assertEqual(cli('verify-candidate', run, task_id)['status'], 'ok')
                    cli('complete', run, task_id, '--agent-id', f'codex-prompter-{task_id}')
                else:
                    write_candidate_only(packet, scene.fixtures[stage])
                    self.assertEqual(cli('verify-candidate', run, task_id)['status'], 'ok')
                    cli('complete', run, task_id, '--agent-id', 'codex-writer-shared')
            else:
                self.fail('Codex workflow did not finish within 120 iterations')

            self.assertTrue(used_auto_plan)
            self.assertTrue(imported_once)
            self.assertGreater(codex_generated_count, 10)
            self.assertTrue(saw_board_reference_images)
            # Standard preset omits manual approval on style_review and video_prompts_review
            self.assertNotIn('style_review', approvals)
            self.assertNotIn('video_prompts_review', approvals)
            self.assertIn('story_review', approvals)
            self.assertIn('storyboard_review', approvals)
            self.assertIn('asset_media_review', approvals)
            self.assertIn('board_media_review', approvals)

            # Final preview + full forensic audit must be 100% clean
            final_prev = cli('preview', run)
            html_body = Path(final_prev['preview_html']).read_text(encoding='utf-8')
            self.assertIn('星穹短剧第一集', html_body)
            self.assertIn('分镜与逐镜首帧', html_body)
            audit_report = cli('audit', run)
            self.assertEqual(audit_report['status'], 'clean', audit_report)

            # Export all 3 targets from the SAME accepted run IR!
            pkg_seedance = base / 'pkg-seedance'
            cli('package', run, '--format', 'external-production', '--target', 'seedance25', '--out', pkg_seedance)
            self.assertTrue(cli('verify-package', pkg_seedance)['passed'])

            pkg_universal = base / 'pkg-universal'
            u_res = cli('package', run, '--format', 'external-production', '--target', 'universal', '--out', pkg_universal)
            self.assertEqual(u_res['target'], 'universal')
            self.assertTrue((pkg_universal / '00_审片看板.html').is_file())
            self.assertTrue((pkg_universal / '_校验/manifest.json').is_file())
            u_html = (pkg_universal / '00_审片看板.html').read_text(encoding='utf-8')
            self.assertIn('03_视觉资产库/', u_html)
            self.assertIn('04_逐镜首帧/', u_html)

            pkg_kling = base / 'pkg-kling'
            k_res = cli('package', run, '--format', 'external-production', '--target', 'kling', '--out', pkg_kling)
            self.assertEqual(k_res['target'], 'kling')
            self.assertTrue(any('kling提示词.txt' in f['path'] for f in k_res['manifest']['files']))

            # Episode 2: test inherit-assets reusing Episode 1 accepted asset_media!
            ep2 = base / 'ep02-codex'
            cli('init', ep2, '--brief', brief_path, '--mode', 'codex', '--approval', 'automatic')
            scene2 = fixtures.V02PipelineTests()
            scene2.run = ep2
            scene2.fixtures = _dynamic_fixtures()
            for stage in ('story', 'story_review', 'style', 'style_review', 'storyboard', 'storyboard_review', 'assets', 'assets_review'):
                pkt = cli('dispatch', ep2, stage)
                cand = scene2.review_candidate(pkt) if pkt['review_target'] else scene2.fixtures[stage]
                write(Path(pkt['output_root']) / 'candidate.json', dict(cand, task_id=pkt['task_id'], schema_version='0.2.0'))
                cli('complete', ep2, pkt['task_id'], '--agent-id', ('rev-' if pkt['review_target'] else 'auth-') + stage)
            inherited = cli('inherit-assets', ep2, '--from-run', run)
            self.assertEqual(len(inherited['inherited']), 6)
            self.assertEqual(inherited['remaining_to_generate'], [])
            self.assertEqual(inherited['stages']['asset_media']['status'], 'submitted')
            self.assertEqual(cli('audit', ep2)['status'], 'clean')

    def test_verify_candidate_rejects_bad_schema_and_smuggled_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            brief_path = _anime_serial_brief(base / 'brief.json')
            run = base / 'check-run'
            cli('init', run, '--brief', brief_path, '--mode', 'codex')
            pkt = cli('dispatch', run, 'story')
            work_dir = Path(pkt['output_root'])
            write(work_dir / 'candidate.json', {'task_id': pkt['task_id'], 'schema_version': '0.2.0', 'type': 'story', 'items': []})
            bad = cli('verify-candidate', run, pkt['task_id'], ok=False)
            self.assertEqual(bad['status'], 'blocked')

            # Valid candidate + smuggled file must be rejected by verify-candidate
            fx = _dynamic_fixtures()['story']
            write(work_dir / 'candidate.json', dict(fx, task_id=pkt['task_id'], schema_version='0.2.0'))
            self.assertEqual(cli('verify-candidate', run, pkt['task_id'])['status'], 'ok')
            (work_dir / 'extra.tmp').write_text('oops', encoding='utf-8')
            smuggled = cli('verify-candidate', run, pkt['task_id'], ok=False)
            self.assertIn('unexpected files', smuggled['reason'])


if __name__ == '__main__':
    unittest.main()
