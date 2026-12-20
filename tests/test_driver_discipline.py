"""Verification suite for the anti-freelancing state-machine driver (`drive`),
`init-brief`, rigid `candidate.template.json` generation, and workspace hygiene guard.
"""
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from tests.test_cli_entry_modes import cli
from tests.test_dynamic_workflow import dynamic_candidate
from tests import test_v02_pipeline as fixtures
from video_flow import driver, engine
from video_flow.contracts import FlowError
from video_flow.storage import read, write

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_isolated_root(base: Path) -> Path:
    """Create a lightweight isolated repo root pointing at real configs & skills."""
    iso = base / 'repo'
    iso.mkdir()
    shutil.copytree(REPO_ROOT / 'config', iso / 'config')
    shutil.copytree(REPO_ROOT / 'video_flow' / 'skills', iso / 'video_flow' / 'skills')
    (iso / 'README.md').write_text('# test\n', encoding='utf-8')
    (iso / 'AGENTS.md').write_text('# test\n', encoding='utf-8')
    return iso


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


class DriverDisciplineTests(unittest.TestCase):
    def test_workspace_hygiene_blocks_freelance_root_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            iso = _make_isolated_root(Path(tmp))
            # Clean repo passes and returns COLLECT_BRIEF_AND_INIT
            res = driver.drive(new=True, root=iso)
            self.assertEqual(res['directive'], 'COLLECT_BRIEF_AND_INIT')
            self.assertTrue(res['stop_for_user'])
            self.assertTrue(res['forbidden_now'])

            # Rogue story.md in repo root triggers hard PROTOCOL_VIOLATION
            rogue = iso / 'story.md'
            rogue.write_text('# freelance script', encoding='utf-8')
            viol = driver.drive(new=True, root=iso)
            self.assertEqual(viol['status'], 'violations')
            self.assertEqual(viol['directive'], 'PROTOCOL_VIOLATION')
            self.assertTrue(viol['stop_for_user'])
            self.assertTrue(any('story.md' in v for v in viol['violations']))
            rogue.unlink()

            # Rogue image or outputs/ dir also triggers PROTOCOL_VIOLATION
            (iso / 'outputs').mkdir()
            (iso / 'outputs' / 'draft.txt').write_text('x', encoding='utf-8')
            viol2 = driver.drive(root=iso)
            self.assertEqual(viol2['directive'], 'PROTOCOL_VIOLATION')
            shutil.rmtree(iso / 'outputs')

            img = iso / 'frame1.png'
            Image.new('RGB', (64, 64), (10, 20, 30)).save(img)
            viol3 = driver.drive(root=iso)
            self.assertEqual(viol3['directive'], 'PROTOCOL_VIOLATION')
            img.unlink()

            # Clean again
            self.assertEqual(driver.drive(new=True, root=iso)['directive'], 'COLLECT_BRIEF_AND_INIT')

    def test_drive_full_lifecycle_templates_idempotency_auto_plan_and_preview_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            iso = _make_isolated_root(base)
            run = base / 'runs' / 'cyber-watchmaker'
            raw_story = base / 'raw_story.txt'
            raw_story.write_text('钟表铺雨夜，老修表匠拧紧发条，霓虹穿过雾气。', encoding='utf-8')

            # 1. init_brief creates brief, imports story, sets active run pointer
            created = driver.init_brief(
                run,
                title='赛博修表匠',
                goal='entertainment',
                form='standalone',
                style='cyberpunk',
                distribution='horizontal',
                duration=24,
                constraints=['全程保留机械齿轮特写', '离线测试，不调用外部视频平台'],
                story_file=raw_story,
                mode='codex',
                root=iso,
            )
            self.assertTrue(created['active_run_set'])
            self.assertEqual(created['route']['writer'], 'script-general')
            self.assertEqual(created['story_import']['status'], 'registered')
            self.assertEqual(driver.get_active_run(root=iso), run.resolve())

            # --no-auto-dispatch previews without mutating checkpoint
            preview_only = driver.drive(auto_dispatch=False, root=iso)
            self.assertEqual(preview_only['directive'], 'DISPATCH_READY_PREVIEW')
            self.assertEqual(preview_only['dispatchable'][0]['stage'], 'story')

            scene = fixtures.V02PipelineTests()
            scene.run = run
            scene.fixtures = _dynamic_fixtures()
            raw_imgs = base / 'raw-imgs'
            raw_imgs.mkdir()

            checked_templates = set()
            checked_in_flight = False
            checked_unmodified_review_blocked = False
            auto_plan_penetrated = False
            preview_stops = []
            img_idx = 0

            for _ in range(100):
                res = driver.drive(root=iso)
                if any('auto-plan completed' in a for a in res.get('auto_actions_performed', [])):
                    auto_plan_penetrated = True
                directive = res['directive']

                if directive == 'READY_TO_PACKAGE':
                    break

                if directive == 'STOP_FOR_USER_APPROVAL':
                    self.assertTrue(res['stop_for_user'])
                    self.assertTrue(Path(res['preview_html']).is_file())
                    for gate in res['awaiting_approval']:
                        engine.approve(run, gate['stage'], 'USER', f"Approved {gate['stage']} via drive")
                        preview_stops.append(gate['stage'])
                    continue

                self.assertEqual(directive, 'SPAWN_SUBAGENTS', res)
                self.assertFalse(res['stop_for_user'])
                self.assertTrue(res['forbidden_now'])

                # Idempotency: calling drive() immediately again must NOT duplicate-dispatch!
                if not checked_in_flight:
                    again = driver.drive(root=iso)
                    self.assertEqual(again['directive'], 'WAIT_OR_COMPLETE_IN_FLIGHT')
                    self.assertEqual(len(again['in_flight_tasks']), len(res['tasks']))
                    checked_in_flight = True

                for card in res['tasks']:
                    task_id = card['task_id']
                    stage = card['stage']
                    tpl_path = Path(card['template_path'])
                    self.assertTrue(tpl_path.is_file(), f'missing template for {stage}')
                    # Template MUST sit in tasks/, never inside work/<task_id>/
                    self.assertEqual(tpl_path.parent.name, 'tasks')
                    tpl = read(tpl_path)
                    checked_templates.add(stage)

                    pkt = read(Path(card['packet_path']))
                    if stage == 'storyboard':
                        self.assertIn('frame_rule_scope', tpl)
                        self.assertEqual(set(tpl['frame_rule_scope']['brief']), {'0', '1'})
                        self.assertIn('LIGHT', tpl['frame_rule_scope']['style'])
                    elif stage == 'assets':
                        self.assertTrue(len(tpl['items']) >= 2)
                    elif stage == 'edit_sound':
                        self.assertEqual(len(tpl['items']), len(scene.fixtures['storyboard']['items']))
                    elif stage == 'video_prompts':
                        self.assertEqual(tpl['video_id'], pkt['fanout']['video_id'])
                        self.assertEqual(tpl['references'], pkt['fanout']['references'])
                    elif card['is_review']:
                        self.assertEqual(tpl['target_sha256'], pkt['input_hashes'][pkt['review_target']])
                        # Copying unmodified template straight into candidate.json MUST fail verify_candidate!
                        if stage == 'asset_media_review' and not checked_unmodified_review_blocked:
                            self.assertIn('observations', tpl)
                            self.assertEqual(len(tpl['observations']), 6)
                            write(Path(pkt['output_root']) / 'candidate.json', tpl)
                            with self.assertRaises(FlowError):
                                engine.verify_candidate(run, task_id)
                            # Even changing verdict='pass' while leaving '待补' must STILL be rejected!
                            tpl_bad = dict(tpl, verdict='pass', criteria=[dict(c, score=4) for c in tpl['criteria']])
                            write(Path(pkt['output_root']) / 'candidate.json', tpl_bad)
                            with self.assertRaises(FlowError):
                                engine.verify_candidate(run, task_id)
                            checked_unmodified_review_blocked = True

                    # Fulfill task cleanly
                    if stage in ('asset_media', 'board_media'):
                        raw_file = raw_imgs / f'img-{img_idx}.png'
                        img_idx += 1
                        Image.new('RGB', (1536, 1024), (40 + img_idx, 80, 120)).save(raw_file)
                        engine.prepare_media(run, task_id, raw_file, f'Codex prompt for {card["item"]}')
                        engine.complete(run, task_id, f'codex-artist-{task_id}')
                    elif card['is_review']:
                        cand = scene.review_candidate(pkt)
                        write(Path(pkt['output_root']) / 'candidate.json',
                              dict(cand, task_id=task_id, schema_version='0.2.0'))
                        self.assertEqual(engine.verify_candidate(run, task_id)['status'], 'ok')
                        engine.complete(run, task_id, f'codex-reviewer-{task_id}')
                    elif stage == 'video_prompts':
                        cand = dynamic_candidate(pkt)
                        write(Path(pkt['output_root']) / 'candidate.json',
                              dict(cand, task_id=task_id, schema_version='0.2.0'))
                        self.assertEqual(engine.verify_candidate(run, task_id)['status'], 'ok')
                        engine.complete(run, task_id, f'codex-prompter-{task_id}')
                    else:
                        write(Path(pkt['output_root']) / 'candidate.json',
                              dict(scene.fixtures[stage], task_id=task_id, schema_version='0.2.0'))
                        self.assertEqual(engine.verify_candidate(run, task_id)['status'], 'ok')
                        engine.complete(run, task_id, f'codex-author-{stage}')
            else:
                self.fail('drive loop did not reach READY_TO_PACKAGE within 100 steps')

            self.assertTrue(checked_in_flight)
            self.assertTrue(checked_unmodified_review_blocked)
            self.assertTrue(auto_plan_penetrated)
            self.assertEqual(set(preview_stops), {'story_review', 'storyboard_review', 'asset_media_review', 'board_media_review'})
            for expected_stage in ('story', 'style', 'storyboard', 'assets', 'edit_sound', 'asset_media', 'board_media', 'video_prompts', 'asset_media_review'):
                self.assertIn(expected_stage, checked_templates)

            # Audit must be 100% clean and package must verify!
            self.assertEqual(engine.audit(run)['status'], 'clean')
            pkg = base / 'out-pkg'
            engine.package(run, format='external-production', out=pkg, target='seedance25')
            self.assertTrue(engine.verify_package(pkg)['passed'])

    def test_cli_drive_new_smoke(self):
        out = cli('drive', '--new')
        self.assertEqual(out['directive'], 'COLLECT_BRIEF_AND_INIT')
        self.assertTrue(out['stop_for_user'])
        self.assertIn('init-brief', out['next_command_after_user_confirms'])


if __name__ == '__main__':
    unittest.main()
