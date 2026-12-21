"""Exercise the real hybrid CLI with local PNG fixtures, not provider calls."""
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from tests.test_driver_discipline import _dynamic_fixtures
from tests.test_dynamic_workflow import dynamic_candidate
from tests import test_v02_pipeline as fixtures
from video_flow import engine
from video_flow.production_runtime import plan_from_inputs
from video_flow.storage import digest, read

ROOT = Path(__file__).resolve().parents[1]


class HybridMediaChoiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.repo = base / 'isolated-cli'
        for folder in ('video_flow', 'config'):
            shutil.copytree(ROOT / folder, self.repo / folder, ignore=shutil.ignore_patterns('__pycache__'))
        self.run = base / 'run with spaces'
        self.checkpoint = self.run / 'checkpoint.json'
        self.image = base / 'local original.png'
        Image.new('RGB', (320, 192), (30, 42, 73)).save(self.image)
        run = self.cli('init', self.run, '--mode', 'codex', '--brief', ROOT/'examples/v02/brief.json',
                       '--approval', 'automatic')
        self.assertFalse(run['entry']['paid_generation_declared'])
        self.fixture = fixtures.V02PipelineTests('runTest')
        self.fixture.run = self.run
        self.fixture.packets = []
        self.fixture.fixtures = _dynamic_fixtures()
        self.fixture.plan_candidate = lambda p: plan_from_inputs(p['inputs'], p['production'])
        self.fixture.prompt_candidate = dynamic_candidate

    def cli(self, *args, succeeds=True):
        proc = subprocess.run([sys.executable, '-m', 'video_flow', *map(str, args)],
                              cwd=self.repo, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(proc.returncode == 0, succeeds, proc.stderr or proc.stdout)
        return json.loads(proc.stdout if succeeds else proc.stderr)

    def cards(self, stage='asset_media'):
        self.fixture.advance(stage)
        directive = self.cli('drive', self.run)
        self.assertEqual(directive['directive'], 'SPAWN_SUBAGENTS', directive)
        cards = [card for card in directive['tasks'] if card['stage'] == stage]
        self.assertTrue(cards)
        for card in cards:
            self.assertIn('optional_import_instead', card)
            self.assertIn('bind', card['spawn_args']['prompt'])
            self.assertIn('只有绑定成功才能开始生图', card['spawn_args']['prompt'])
        return cards

    def choose_import(self, card, path=None, *, succeeds=True):
        command = shlex.split(card['optional_import_instead'])
        self.assertEqual(command[:3], ['python', '-m', 'video_flow'])
        self.assertEqual(command[-1], '<LOCAL_IMAGE>')
        return self.cli(*command[3:-1], path or self.image, succeeds=succeeds)

    def test_default_drive_card_imports_unstarted_asset_once_and_keeps_review(self):
        first, second = self.cards()
        old_task = first['task_id']
        before = read(self.checkpoint)
        initial = before['stages']['asset_media']['item_states'][first['item']]
        sibling = before['stages']['asset_media']['item_states'][second['item']]
        self.assertEqual(initial['attempts'], 1)
        reopened = self.cli('drive', self.run)['in_flight_tasks']
        self.assertEqual({x['task_id']: x['optional_import_instead'] for x in reopened},
                         {x['task_id']: x['optional_import_instead'] for x in (first, second)})
        self.assertEqual(read(self.checkpoint), before)
        result = self.choose_import(first)
        operation = result['import_operation']
        fresh_task = operation['task_id']
        state = read(self.checkpoint)
        self.assertNotEqual(old_task, fresh_task)
        assets = state['stages']['asset_media']
        self.assertEqual(assets['item_states'][first['item']], dict(status='done', attempts=1, task_id=fresh_task))
        self.assertEqual(assets['item_states'][second['item']], sibling)
        self.assertEqual(state['tasks'][old_task]['status'], 'stale')
        self.assertIsNone(state['tasks'][old_task]['agent_id'])
        self.assertEqual(state['tasks'][fresh_task]['agent_id'], 'import:' + fresh_task)
        registered = assets['results'][first['item']]
        self.assertEqual(registered['source'], 'imported')
        self.assertEqual(registered['original_filename'], self.image.name)
        self.assertEqual(registered['original_sha256'], digest(self.image))
        self.assertEqual(operation['source_sha256'], digest(self.image))
        self.assertEqual(operation['file_sha256'], digest(self.run/registered['file']))
        self.assertNotEqual(operation['source_sha256'], operation['file_sha256'])
        self.assertEqual(registered['revision'], 1)
        self.assertFalse(operation['reused'])
        self.assertNotIn('asset_media_review', result['ready'])

        frozen = self.checkpoint.read_bytes()
        again = self.choose_import(first)['import_operation']
        self.assertEqual(again, dict(operation, reused=True))
        self.assertEqual(self.checkpoint.read_bytes(), frozen)
        error = self.cli('bind', self.run, old_task, 'synthetic-late-worker', succeeds=False)
        self.assertIn('stale task', error['reason'])
        alternative = self.image.with_name('another local image.png')
        Image.new('RGB', (320, 192), (60, 70, 80)).save(alternative)
        error = self.choose_import(first, alternative, succeeds=False)
        self.assertIn('already imported', error['reason'])
        self.assertEqual(self.checkpoint.read_bytes(), frozen)

        # The other card can still take the native route using a local PNG as a test stand-in.
        artist = 'synthetic-media-artist'
        self.cli('bind', self.run, second['task_id'], artist)
        self.cli('prepare-media', self.run, second['task_id'], '--source', self.image, '--prompt', 'Synthetic fixture')
        self.cli('complete', self.run, second['task_id'], '--agent-id', artist)
        for item in result['ready_items']['asset_media']:
            self.cli('import-media', self.run, '--stage', 'asset_media', '--reference-key', item, '--file', self.image)
        review = self.cli('drive', self.run)
        card = next(card for card in review['tasks'] if card['stage'] == 'asset_media_review')
        packet = read(Path(card['packet_path']))
        self.assertTrue(card['is_review'])
        self.assertEqual(packet['review_target'], 'asset_media')
        self.assertIn('observations', read(Path(card['template_path'])))
        self.assertEqual(engine.status(self.run)['stages']['asset_media']['status'], 'submitted')

    def test_bound_worker_cannot_be_replaced_and_wait_card_offers_no_switch(self):
        cards = self.cards()
        for i, card in enumerate(cards):
            self.cli('bind', self.run, card['task_id'], f'synthetic-author-{i}')
        self.assertEqual(self.cli('drive', self.run, '--limit', 2)['directive'], 'WAIT_OR_COMPLETE_IN_FLIGHT')
        waiting = self.cli('drive', self.run, '--limit', 2)['in_flight_tasks']
        self.assertTrue(all('optional_import_instead' not in x for x in waiting))
        self.assertEqual({x['agent_id'] for x in waiting}, {'synthetic-author-0', 'synthetic-author-1'})
        self.assertTrue(all(x['status'] == 'running' for x in waiting))
        frozen = self.checkpoint.read_bytes()
        result = self.choose_import(cards[0], succeeds=False)
        self.assertIn('already running', result['reason'])
        self.assertEqual(self.checkpoint.read_bytes(), frozen)

    def test_invalid_local_image_keeps_original_reservation_and_retry_budget(self):
        first = self.cards()[0]
        invalid = self.image.with_name('not decodable.png')
        invalid.write_text('An ordinary invalid image fixture', encoding='utf-8')
        frozen = self.checkpoint.read_bytes()
        paths = set((self.run/'tasks').iterdir())
        result = self.choose_import(first, invalid, succeeds=False)
        self.assertIn('invalid image', result['reason'])
        self.assertEqual(self.checkpoint.read_bytes(), frozen)
        self.assertEqual(set((self.run/'tasks').iterdir()), paths)
        self.assertFalse(self.choose_import(first)['import_operation']['reused'])

    def test_existing_worker_outputs_are_not_discarded_even_if_unbound(self):
        first = self.cards()[0]
        self.cli('prepare-media', self.run, first['task_id'], '--source', self.image, '--prompt', 'Synthetic fixture')
        packet = read(Path(first['packet_path']))
        output_file = self.run / packet['fanout']['target_file']
        frozen = self.checkpoint.read_bytes()
        produced_sha = digest(output_file)
        result = self.choose_import(first, succeeds=False)
        self.assertIn('already has work outputs', result['reason'])
        self.assertEqual(self.checkpoint.read_bytes(), frozen)
        self.assertEqual(digest(output_file), produced_sha)

    def test_does_not_guess_that_an_untracked_older_dispatch_has_not_started(self):
        self.fixture.advance('asset_media')
        key = self.cli('status', self.run)['ready_items']['asset_media'][0]
        task = self.cli('dispatch', self.run, 'asset_media', key)
        frozen = self.checkpoint.read_bytes()
        result = self.cli('import-media', self.run, '--reference-key', key, '--file', self.image, succeeds=False)
        self.assertIn('not an unstarted import-choice reservation', result['reason'])
        self.assertEqual(self.checkpoint.read_bytes(), frozen)
        self.assertEqual(read(self.checkpoint)['tasks'][task['task_id']]['status'], 'dispatched')

    def test_import_first_frame_preserves_board_review_dependency(self):
        first = self.cards('board_media')[0]
        source = self.choose_import(first)['import_operation']
        state = read(self.checkpoint)
        stored = state['stages']['board_media']['results'][first['item']]
        self.assertEqual(stored['source'], 'imported')
        self.assertEqual(stored['board_id'], first['item'])
        self.assertTrue(stored['consumed_refs'])
        self.assertEqual(stored['sha256'], source['file_sha256'])
        self.assertNotIn('video_prompts', engine.status(self.run)['ready'])
