"""Locked v0.2 review/evidence/budget boundaries; fixtures never certify generated picture quality."""
from copy import deepcopy
import unittest
from video_flow import engine
from video_flow.contracts import FlowError, review_v1_check, validate_item_feedback
from video_flow.storage import read, write, digest
import test_v02_pipeline as fixtures


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.V02PipelineTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.run = self.f.run

    def media_review(self):
        self.f.advance('asset_media_review')
        packet = self.f.dispatch('asset_media_review')
        return packet, self.f.review_candidate(packet)

    def test_pass_binds_observations_to_actual_files(self):
        packet, good = self.media_review()
        old = (self.run/'checkpoint.json').read_bytes()
        def bad(fn, message):
            c = deepcopy(good); fn(c); self.f.put(packet, c)
            with self.assertRaisesRegex(FlowError, message):
                engine.submit(self.run, packet['task_id'])
            self.assertEqual((self.run/'checkpoint.json').read_bytes(), old)
        bad(lambda x:x.pop('observations'), 'observations')
        bad(lambda x:x['observations'].pop(), 'target IDs')
        bad(lambda x:x['observations'].append(x['observations'][0]), 'target IDs')
        bad(lambda x:x['observations'][0].update(target_id='NOT-A-FRAME'), 'target IDs')
        bad(lambda x:x['observations'][0].update(media_sha256='0'*64), 'hash mismatch')
        bad(lambda x:x['observations'][0].update(observation=' 已检查。'), 'placeholder')
        bad(lambda x:x['criteria'][0].update(evidence='OK!'), 'placeholder')
        media = self.run/packet['inputs']['asset_media']['items'][0]['file']
        original = media.read_bytes()
        media.write_bytes(original + b'x')
        bad(lambda x:None, 'hash mismatch')
        media.write_bytes(original)
        self.f.put(packet, good)
        self.assertEqual(engine.submit(self.run, packet['task_id'])['stages']['asset_media']['status'], 'accepted')

    def test_targeted_repair_keeps_other_results_and_scopes_feedback(self):
        packet, candidate = self.media_review()
        state = read(self.run/'checkpoint.json')
        results = state['stages']['asset_media']['results']
        keys = sorted(results)
        a, b = keys[:2]
        candidate.update(verdict='revise', issues=[
            dict(severity='P1', location=a, reason='A sleeve changes side', target_ids=[a]),
            dict(severity='P1', location=b, reason='B distinct physical detail', target_ids=[b])])
        self.f.put(packet, candidate)
        with self.assertRaisesRegex(FlowError, 'explicit repair scope'):
            engine.submit(self.run, packet['task_id'])
        candidate['repair'] = dict(scope='items', target_ids=[a,b])
        self.f.put(packet, candidate)
        after = engine.submit(self.run, packet['task_id'])
        self.assertEqual(set(after['ready_items']['asset_media']), {a,b})
        current = read(self.run/'checkpoint.json')
        for key in keys[2:]:
            self.assertEqual(results[key], current['stages']['asset_media']['results'][key])
            self.assertEqual(state['stages']['asset_media']['item_states'][key],
                             current['stages']['asset_media']['item_states'][key])
        task = self.f.dispatch('asset_media', a)
        self.assertEqual([x['target_ids'] for x in task['repair_feedback']['issues']], [[a]])
        self.assertEqual([x['target_id'] for x in task['repair_feedback']['observations']], [a])
        self.assertNotIn('B distinct physical detail', str(task['repair_feedback']))
        self.assertNotIn('asset_media', current['artifacts'])
        self.assertTrue(any(row['stage']=='asset_media' for row in current['history']))

    def test_scope_holdout_no_assumptions_about_single_or_global_issue(self):
        # Whole-batch is permitted even when a single representative frame demonstrates a shared cause.
        review = {'verdict':'revise', 'issues':[{'target_ids':['C']}],
                  'repair':{'scope':'all','reason':'Shared color transform made neutral paper green.'}}
        self.assertEqual(validate_item_feedback(review, {'A','B','C'}), {'A','B','C'})
        text_target = {'type':'story', 'items':[{'id':'SC01'}]}
        review = {'verdict':'pass', 'criteria':[{'evidence':'Scene SC01 preserves the stated goal.'}],
                  'issues':[{'target_ids':['missing']}]}
        with self.assertRaisesRegex(FlowError, 'unknown issue target_ids'):
            review_v1_check(review, text_target)

    def test_full_repair_requires_a_reason_and_resets_whole_assembly(self):
        packet, candidate = self.media_review()
        keys=set(candidate['coverage'])
        candidate.update(verdict='revise', issues=[dict(severity='P1',location='all',
            reason='Every silhouette occupies the entire canvas')], repair={'scope':'all','reason':'  '})
        self.f.put(packet, candidate)
        with self.assertRaisesRegex(FlowError, 'specific reason'):
            engine.submit(self.run, packet['task_id'])
        candidate['repair']['reason']='Uniform crop truncated all heads.'
        self.f.put(packet, candidate)
        self.assertEqual(set(engine.submit(self.run, packet['task_id'])['ready_items']['asset_media']), keys)

    def test_bad_local_scopes_rejected(self):
        review = {'verdict':'revise','issues':[{'target_ids':['A']}],
                  'repair':{'scope':'items','target_ids':['A']}}
        for targets in ([],['Z'],['A','B'],['A','A']):
            with self.subTest(targets=targets), self.assertRaises(FlowError):
                validate_item_feedback(dict(review,repair={'scope':'items','target_ids':targets}), {'A','B'})
        with self.assertRaises(FlowError):
            validate_item_feedback(dict(review,issues=[{'location':'A only'}]), {'A','B'})

    def test_budget_wait_and_resume_do_not_dispatch_paid_or_spend_new_attempt(self):
        p=self.f.dispatch('story')
        ident=p['task_id']
        original=read(self.run/'checkpoint.json')['stages']['story']['attempts']
        paused=engine.retry(self.run, ident, 'Missing approved pronunciation', kind='needs_input')
        self.assertNotIn('story', paused['ready'])
        self.assertEqual(paused['blocked'][0]['kind'], 'needs_input')
        with self.assertRaises(FlowError):
            engine.dispatch(self.run,'story')
        self.f.put(p,self.f.fixtures['story'])
        with self.assertRaises(FlowError):
            engine.submit(self.run, ident)
        resumed=engine.resume(self.run, ident, 'Human supplied pronunciation')
        self.assertEqual(resumed['stages']['story']['attempts'], original)
        self.assertEqual(resumed['stages']['story']['task_id'], ident)
        self.assertEqual(resumed['stages']['story']['status'],'running')
        for n in range(3):
            if n: ident=self.f.dispatch('story')['task_id']
            summary=engine.retry(self.run, ident,'Content revision needed')
        self.assertNotIn('story', summary['ready'])
        self.assertEqual(summary['blocked'][0]['kind'],'repair_budget_exhausted')
        with self.assertRaises(FlowError):
            engine.dispatch(self.run,'story')

    def test_item_budget_wait_and_sibling_status(self):
        self.f.advance('asset_media')
        ready=engine.status(self.run)['ready_items']['asset_media']
        key=ready[0]
        task=engine.dispatch(self.run,'asset_media',key)
        paused=engine.retry(self.run,task['task_id'],'Image tool offline',kind='tool_blocked')
        self.assertIn('asset_media',paused['ready'])
        self.assertNotIn(key,paused['ready_items']['asset_media'])
        self.assertEqual(paused['blocked'][0]['item'],key)
        before=read(self.run/'checkpoint.json')
        engine.resume(self.run,task['task_id'],'Tool available')
        after=read(self.run/'checkpoint.json')
        self.assertEqual(len(before['tasks']),len(after['tasks']))
        cell=after['stages']['asset_media']['item_states'][key]
        self.assertEqual(cell['status'],'dispatched')
        self.assertEqual(cell['attempts'],1)
        for n in range(3):
            if n: task=engine.dispatch(self.run,'asset_media',key)
            summary=engine.retry(self.run,task['task_id'],'Importer could not read this image')
        self.assertNotIn(key,summary['ready_items']['asset_media'])
        self.assertIn(ready[1],summary['ready_items']['asset_media'])
        self.assertEqual(summary['blocked'][0]['kind'],'repair_budget_exhausted')
        with self.assertRaises(FlowError):
            engine.dispatch(self.run,'asset_media',key)

    def test_historical_locked_snapshot_keeps_original_contract(self):
        # Recreate the workflow lock shape that d59576c initialized, before running any task.
        wp=self.run/'standard/workflow.json'; w=read(wp); del w['review_protocol']; write(wp,w)
        sp=self.run/'checkpoint.json'; state=read(sp); state['standard_hashes']['workflow.json']=digest(wp); write(sp,state)
        packet, candidate=self.media_review()
        self.assertNotIn('review_protocol',packet)
        self.assertNotIn('observations',candidate)
        self.f.put(packet,candidate)
        result=engine.submit(self.run, packet['task_id'])
        self.assertEqual(result['stages']['asset_media']['status'],'accepted')
        self.assertNotIn('blocked',result)
