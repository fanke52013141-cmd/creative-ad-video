"""Offline regression for the manual-review gate and selective media rework."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PIL import Image

from tests.test_cli_entry_modes import BRIEF, cli
from tests import test_v02_pipeline as fixtures
from tests.test_dynamic_workflow import dynamic_candidate
from video_flow import driver
from video_flow.production_runtime import plan_from_inputs
from video_flow.storage import digest, read, write


def from_card(result, stage):
    return read(Path(next(c['packet_path'] for c in result['tasks'] if c['stage'] == stage)))


class ManualRevisionHandoff(TestCase):
    def test_user_gate_carries_prior_version_and_reopens_independent_review(self):
        with TemporaryDirectory() as scratch:
            base = Path(scratch)
            run = base/'run'
            cli('init', run, '--brief', BRIEF, '--mode', 'production')
            fixture_story = fixtures.f01_artifacts()['story']

            def submit(packet, candidate, actor):
                write(Path(packet['output_root'])/'candidate.json',
                      dict(candidate, task_id=packet['task_id'], schema_version='0.2.0'))
                cli('verify-candidate', run, packet['task_id'])
                return cli('complete', run, packet['task_id'], '--agent-id', actor)

            original = cli('dispatch', run, 'story')
            submit(original, fixture_story, 'synthetic-author-v1')
            author_v1 = read(run/'checkpoint.json')['artifacts']['story']
            reviewer = cli('dispatch', run, 'story_review')
            submit(reviewer, fixtures.V02PipelineTests().review_candidate(reviewer), 'synthetic-reviewer-v1')
            gate = driver.drive(run, root=base)
            self.assertEqual(gate['directive'], 'STOP_FOR_USER_APPROVAL')
            note = '让第二个场景先听到铃声，再看向门口；保留原来的人物。'
            cli('invalidate', run, 'story_review', '--reason', note)
            card = driver.drive(run, root=base)
            packet = from_card(card, 'story')
            self.assertNotEqual(packet['task_id'], original['task_id'])
            self.assertEqual(card['tasks'][0]['spawn_args']['fork_turns'], 'none')
            feedback = packet['repair_feedback']
            self.assertEqual((feedback['source'], feedback['reason']), ('user', note))
            self.assertEqual(feedback['previous']['ref'], author_v1)
            self.assertEqual(feedback['previous']['artifact'], read(run/author_v1['path']))
            self.assertNotIn('story', packet['inputs'], 'Previous version is not a current upstream artifact')
            revised = submit(packet, fixture_story, 'synthetic-author-v2')
            self.assertEqual('submitted', revised['stages']['story']['status'])
            self.assertEqual('pending', revised['stages']['story_review']['status'])
            self.assertEqual('story_review', driver.drive(run, root=base)['tasks'][0]['stage'])

    def test_late_prop_change_keeps_board_and_review_and_reaches_package(self):
        with TemporaryDirectory() as scratch:
            fixture = fixtures.V02PipelineTests()
            fixture.prepare(Path(scratch), dynamic=True)
            for shot in fixture.fixtures['storyboard']['items']:
                shot.update(shot_size='中景', camera_position='平视')
                for binding in shot['asset_bindings']:
                    binding['visible_in_first_frame'] = not binding['asset_id'].startswith('PROP')
            fixture.plan_candidate = lambda packet: plan_from_inputs(packet['inputs'], packet['production'])
            fixture.prompt_candidate = dynamic_candidate
            fixture.advance()
            run = fixture.run
            before = read(run/'checkpoint.json')
            prop = 'PROP001.default.front'
            note = '仅修改镜中后段才出现的道具颜色，保持首帧不变。'
            self.assertEqual(driver.drive(run, root=fixture.root)['directive'], 'READY_TO_PACKAGE')
            self.assertEqual(cli('impact', run, '--reference-key', prop)['affected_items'],
                             {'video_prompts': ['PROMPT-V001']})
            cli('invalidate', run, 'asset_media', '--item', prop, '--reason', note)
            after = read(run/'checkpoint.json')
            for stage in ('board_media','board_media_review'):
                self.assertEqual(after['stages'][stage], before['stages'][stage], stage)
                self.assertEqual(after['artifacts'][stage], before['artifacts'][stage], stage)
            cells = after['stages']['video_prompts']['item_states']
            self.assertEqual(cells['PROMPT-V001']['status'], 'pending')
            self.assertEqual(cells['PROMPT-V002'], before['stages']['video_prompts']['item_states']['PROMPT-V002'])

            packet = from_card(driver.drive(run, root=fixture.root), 'asset_media')
            self.assertEqual(packet['repair_feedback']['reason'], note)
            previous = packet['repair_feedback']['previous']['artifact']
            self.assertEqual(previous, before['stages']['asset_media']['results'][prop])
            self.assertEqual(previous['item'], prop)
            self.assertNotIn('previous_items', packet['repair_feedback'])
            candidate = fixture.media_candidate(packet)
            image = run/candidate['file']
            with Image.open(image) as saved:
                size = saved.size
            Image.new('RGB', size, (128, 33, 27)).save(image, 'PNG')
            candidate.update(sha256=digest(image), task_id=packet['task_id'], schema_version='0.2.0')
            write(Path(packet['output_root'])/'candidate.json', candidate)
            cli('verify-candidate', run, packet['task_id'])
            cli('complete', run, packet['task_id'], '--agent-id', 'synthetic-asset-r2')

            # Complete the remaining local fixture tasks; drive must reach a green
            # package state rather than IDLE with a detached board review.
            fixture.advance()
            self.assertEqual(driver.drive(run, root=fixture.root)['directive'], 'READY_TO_PACKAGE')
            final = read(run/'checkpoint.json')
            self.assertEqual(final['artifacts']['board_media_review'], before['artifacts']['board_media_review'])
            self.assertNotEqual(final['artifacts']['video_prompts'], before['artifacts']['video_prompts'])
            affected_prompt = final['stages']['video_prompts']['results']['PROMPT-V001']
            updated = next(x for x in affected_prompt['consumed_refs'] if x['reference_key'] == prop)
            self.assertEqual(updated['sha256'], candidate['sha256'])
            self.assertNotEqual(updated['sha256'], previous['sha256'])
            self.assertEqual(final['stages']['video_prompts']['results']['PROMPT-V002'],
                             before['stages']['video_prompts']['results']['PROMPT-V002'])
            self.assertEqual(cli('audit', run)['status'], 'clean')
