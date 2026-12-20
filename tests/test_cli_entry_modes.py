"""Exercise user-facing entry points without replacing the locked Skill source."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BRIEF = ROOT / 'examples/v02/brief.json'


def cli(*args, ok=True):
    out = subprocess.run([sys.executable, '-m', 'video_flow', *map(str,args)],
                         capture_output=True, cwd=ROOT, text=True, encoding='utf-8')
    if bool(out.returncode) == ok:
        raise AssertionError(out.stderr or out.stdout)
    return json.loads(out.stdout if ok else out.stderr)


class CLIEntryModes(unittest.TestCase):
    def test_text_legacy_and_import_mode_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for mode in ('text', 'legacy-media', 'production'):
                with self.subTest(mode=mode):
                    run = base/mode
                    created = cli('init', run, '--brief', BRIEF, '--mode', mode)
                    checkpoint = (run/'checkpoint.json').read_bytes()
                    shown = cli('status', run)
                    self.assertEqual(created['entry'], shown['entry'])
                    self.assertEqual(shown['entry']['mode'], mode)
                    self.assertFalse(shown['entry']['automatically_invokes_generation'])
                    self.assertEqual(checkpoint, (run/'checkpoint.json').read_bytes())
                    if mode == 'production':
                        self.assertEqual('dynamic', shown['entry']['prompt_style'])
                        self.assertEqual('import', shown['entry']['media_mode'])
                        self.assertFalse(shown['entry']['paid_generation_declared'])
                        self.assertEqual('ready', cli('preflight', run)['status'])
                    else:
                        self.assertEqual(mode == 'legacy-media', 'board_media' in shown['stages'])

    def test_incompatible_flags_are_rejected_before_creating_any_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)/'should-not-exist'
            out = cli('init', run, '--mode', 'text', '--media', '--brief', BRIEF, ok=False)
            self.assertIn('text mode cannot', out['reason'])
            self.assertFalse(run.exists())

    def test_historical_media_flag_still_locks_the_legacy_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)/'legacy'
            created = cli('init', run, '--brief', BRIEF, '--media')
            self.assertEqual('legacy-media', created['entry']['mode'])
            self.assertFalse((run/'standard'/'production.json').exists())
            self.assertIn('board_media', cli('status', run)['stages'])

    def test_cli_pauses_and_resumes_same_locked_task_without_rework(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)/'pause'
            cli('init', run, '--mode', 'production', '--brief', BRIEF)
            dispatched = cli('dispatch', run, 'story')
            task = dispatched['task_id']
            cli('bind', run, task, 'fixture-writer')
            paused = cli('retry', run, task, '--kind', 'tool_blocked', '--reason', 'fixture tool unavailable')
            self.assertNotIn('story', paused['ready'])
            self.assertTrue(any(row['stage']=='story' for row in paused['blocked']))
            resumed = cli('resume', run, task, '--reason', 'fixture recovered')
            self.assertEqual(task, resumed['stages']['story']['task_id'])
            self.assertEqual(1, resumed['stages']['story']['attempts'])
            self.assertEqual('running', resumed['stages']['story']['status'])
            cli('resume', run, task, '--reason', 'already recovered', ok=False)
