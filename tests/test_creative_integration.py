"""Exercise the Codex driver offline with synthetic pixels, never a live provider."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from tests.test_driver_discipline import _make_isolated_root, _dynamic_fixtures, fixtures, dynamic_candidate
from tests.test_review_flow import role_review
from video_flow import driver, engine, creative, style_flow
from video_flow.storage import read, write
from video_flow.contracts import FlowError


class CreativeIntegration(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = _make_isolated_root(self.base)
        self.run_path = self.base / 'run'
        self.image = self.base / 'sample.png'
        Image.new('RGB', (1024, 576), 'blue').save(self.image)

    def create(self, **kwargs):
        driver.init_brief(self.run_path, title='Test', goal='brand', form='standalone',
                          creative_flow=True, distribution='horizontal', duration=24,
                          constraints=['first', 'second'], root=self.root, **kwargs)

    def test_mixed_reference(self):
        self.create(style_text='warm', style_references=[self.image])
        run = self.run_path
        style_flow.submit_analysis(run, dict(test_scene='table', style_summary='warm',
                                             positive_prompt='amber', negative_prompt='blue'))
        result = style_flow.style_directive(run)
        self.assertEqual(len(result['preview_tasks']), 1)
        self.assertIn('01.png', result['preview_tasks'][0]['spawn_args']['prompt'])
        style_flow.record_preview(run, 'STYLE_OPTION_01', self.image)
        revised = style_flow.lock_style(run, 'STYLE_OPTION_01', adjustments='soft shadows')
        self.assertEqual(revised['status'], 'preview_required')
        Image.new('RGB', (512, 288), 'green').save(self.image)
        style_flow.record_preview(run, revised['option'], self.image)
        lock = style_flow.lock_style(run, revised['option'])
        self.assertEqual(lock['adjustments'], 'soft shadows')
        self.assertEqual(lock['source_kind'], 'mixed')
        self.assertTrue(Path(lock['style_board_html']).is_file())
        with self.assertRaises(FlowError):
            style_flow.initialize_style(run)

    def test_explore(self):
        from video_flow import concepts
        self.create(explore_ideas=True)
        run = self.run_path
        with self.assertRaises(FlowError):
            engine.dispatch(run, 'story')
        cards = driver.drive(run, root=self.root)['tasks']
        self.assertEqual(len(cards), 3)
        for card in cards:
            write(run / 'concepts' / (card['role'] + '.json'), dict.fromkeys(concepts.FIELDS, card['role']))
        self.assertTrue(driver.drive(run, root=self.root)['stop_for_user'])
        concepts.select(run, 'visual')
        card = driver.drive(run, root=self.root)['tasks'][0]
        self.assertEqual(read(card['packet_path'])['concept']['name'], 'visual')

    def test_pipeline(self):
        self.create()
        run = self.run_path
        fixture = fixtures.V02PipelineTests()
        fixture.run = run
        fixture.fixtures = _dynamic_fixtures()
        groups = previews = reviewers = previous = 0
        revised = False
        for _ in range(80):
            res = driver.drive(run, root=self.root)
            directive = res['directive']
            if directive == 'READY_TO_PACKAGE':
                break
            if directive == 'STOP_FOR_USER_APPROVAL':
                for gate in res['awaiting_approval']:
                    if gate['reviews'] == 'board_media' and not revised:
                        engine.invalidate_item(run, 'board_media', 'SB002', 'adjust framing')
                        revised = True
                    else:
                        engine.approve(run, gate['stage'], 'USER', 'test acceptance')
                continue
            if directive == 'STYLE_ANALYSIS_REQUIRED':
                style_flow.submit_analysis(run, dict(test_scene='same shot', style_summary='open',
                                                     positive_prompt='warm', negative_prompt='blur'))
                continue
            if directive == 'STYLE_PROPOSALS_REQUIRED':
                style_flow.submit_proposals(run, [dict(name=str(i), rationale='test', positive_prompt=f'option {i}',
                                                       negative_prompt='blur') for i in range(5)])
                continue
            if directive == 'STYLE_PREVIEWS_REQUIRED':
                for task in res['preview_tasks']:
                    previews += 1
                    image = self.base / 'test.png'
                    Image.new('RGB', (512, 288), (previews, 100, 0)).save(image)
                    style_flow.record_preview(run, task['item'], image)
                continue
            if directive == 'STOP_FOR_STYLE_SELECTION':
                self.assertEqual(previews, 5)
                style_flow.lock_style(run, 'STYLE_OPTION_03')
                continue
            self.assertEqual(directive, 'SPAWN_SUBAGENTS')
            for card in res['tasks']:
                stage, task_id = card['stage'], card['task_id']
                if card.get('native_quad'):
                    groups += 1
                    for action in ('bind', 'prepare', 'finish'):
                        creative.quad_operation(action, run, card['task_ids'], 'artist-' + task_id,
                                                self.image, 'Synthetic cell test')
                    continue
                packet = read(card['packet_path'])
                if stage == 'script_panel':
                    reviewers += 1
                    draft = role_review(packet)
                    draft['coverage'] = packet['output_contract']['coverage']
                    write(Path(card['packet_path']).with_suffix('').with_suffix('.draft.json'), draft)
                    creative.record_review(run, packet['role'], 'panel-' + packet['role'])
                    continue
                if stage in ('asset_media', 'board_media'):
                    self.assertEqual(packet['style_lock']['selection'], 'STYLE_OPTION_03')
                    if card['item'] == 'SB002':
                        self.assertIn('edit_source', packet)
                    if packet['inputs'].get('continuity', {}).get('previous_image_bound'):
                        previous += 1
                    engine.prepare_media(run, task_id, self.image, 'Synthetic image')
                else:
                    data = (fixture.review_candidate(packet) if card['is_review'] else
                            dynamic_candidate(packet) if stage == 'video_prompts' else fixture.fixtures[stage])
                    write(Path(packet['output_root']) / 'candidate.json',
                          dict(data, task_id=task_id, schema_version='0.2.0'))
                engine.complete(run, task_id, 'worker-' + task_id)
        self.assertEqual(directive, 'READY_TO_PACKAGE')
        self.assertEqual((groups, reviewers), (2, 4))
        self.assertTrue(revised and previous)
        self.assertTrue(Path(res['validation']['project_index']).is_file())
        out = self.base / 'package'
        engine.package(run, format='external-production', target='seedance25', out=out)
        engine.verify_package(out)
        engine.invalidate(run, 'style', 'change palette')
        self.assertEqual(driver.drive(run, root=self.root)['directive'], 'STYLE_ANALYSIS_REQUIRED')
