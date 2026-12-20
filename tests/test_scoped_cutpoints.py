"""High-risk readability and the exact worker projection; no image-quality claim."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from tests.test_v02_pipeline import f01_artifacts
from video_flow.contracts import FlowError
from video_flow.production_runtime import check_artifact, slice_packet
from video_flow.storage import digest


class ScopedCutpoints(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run = Path(tmp.name)
        art = self.art = f01_artifacts()
        self.cfg = {'production': {'selected_mode': 'r', 'prompt_style': 'dynamic', 'frame_contract': 'scoped_v1'},
                    'platform': {'modes': {'r': {'max_images': 12}}}}
        art['brief'] = {'duration_seconds': 24, 'constraints': ['画面不得带商标', '只在S009出现考分'], 'style':'realism'}
        art['style']['items'].append(dict(art['style']['items'][0], id='REVEAL', rule='S009揭开卷子'))
        self.shot = art['storyboard']['items'][0]
        self.shot.update(split_points_ms=[1000], split_states={'1000':'同一孩子垂眼看手机'})
        art['storyboard']['frame_rule_scope'] = {'brief': {'0':'all','1':['S009']}, 'style':{'LIGHT':'all','REVEAL':['S009']}}
        for shot in art['storyboard']['items']:
            for bind in shot['asset_bindings']:
                bind['visible_in_first_frame'] = True
                if bind['asset_id'] == 'PROP001': bind['first_frame_view'] = 'back'
        self.bind = self.shot['asset_bindings'][-1]
        self.bind.update(view_sensitive=True, supplemental_view='front', split_visibility={'1000':{'visible': True, 'view':'back'}})
        prop = art['assets']['items'][2]
        prop['media_requirements'].append(dict(prop['media_requirements'][0], view='back', reference_key='PROP001.default.back'))
        rows = []
        for asset in art['assets']['items']:
            for m in asset['media_requirements']:
                key = m['reference_key']
                path = self.run/(key+'.png')
                path.write_bytes(key.encode())
                rows.append(dict(m, item=key, reference_key=key, asset_id=asset['id'], canonical_name=key,
                                 file=path.name, sha256=digest(path), kind=asset['kind'], revision=1))
        art['asset_media'] = {'items': rows}
        self.keys = [r['reference_key'] for r in rows if r['asset_id'].endswith('001')]

    def packet(self, t=0, sid='S001'):
        span = {'span_id':'SP01','shot_id':sid,'source_start_ms':t,'source_end_ms':2000}
        panel = {'span_id':'SP01','composition':'开场' if not t else '同一孩子垂眼看手机','reference_keys':self.keys}
        spec = {'panels':[panel], 'reference_keys':self.keys, 'video_id':'V01'}
        self.art['production_plan'] = {'segments':[{'video_id':'V01','source_spans':[span]}], 'boards':[spec]}
        projection, refs = slice_packet({'fanout':{'mode':'per_board'}, 'inputs':list(self.art)}, spec, self.art, self.run, self.cfg)
        return projection, {r['reference_key'] for r in refs}

    def test_at_zero_and_continuation_never_see_hidden_side_or_other_shot(self):
        for t in (0,1000):
            inputs, keys = self.packet(t)
            self.assertIn('PROP001.default.back', keys)
            self.assertNotIn('PROP001.default.front', keys)
            self.assertEqual(inputs['brief']['constraints'], ['画面不得带商标'])
            self.assertNotIn('S009', str(inputs))
            self.assertEqual([x['id'] for x in inputs['style']['items']], ['LIGHT'])
            self.assertEqual(set(inputs['production_plan']['boards'][0]['reference_keys']), keys)

    def test_explicit_reveal_or_withdrawal_at_cut_changes_ref(self):
        self.bind['split_visibility']['1000'] = {'visible':True,'view':'front'}
        _, keys = self.packet(1000)
        self.assertIn('PROP001.default.front', keys)
        self.assertNotIn('PROP001.default.back', keys)
        self.bind['split_visibility']['1000'] = {'visible':False}
        _, keys = self.packet(1000)
        self.assertFalse(any(x.startswith('PROP') for x in keys))

    def test_ambiguous_cut_and_undeclared_cut_and_lost_rules_are_blocked(self):
        del self.bind['split_visibility']
        with self.assertRaisesRegex(FlowError, 'split_visibility'): self.packet(1000)
        self.bind['split_visibility']={'999':{'visible':False}}
        with self.assertRaisesRegex(FlowError, 'undeclared cutpoint'):
            check_artifact(self.art['storyboard'],'storyboard',self.art,self.cfg)
        del self.bind['split_visibility']
        del self.art['storyboard']['frame_rule_scope']['brief']['0']
        with self.assertRaisesRegex(FlowError,'every approved rule'):
            check_artifact(self.art['storyboard'],'storyboard',self.art,self.cfg)

    def test_ambiguous_or_invalid_view_is_blocked_at_asset_review(self):
        for value in ('not-an-approved-view', None):
            self.bind['first_frame_view'] = value
            with self.assertRaisesRegex(FlowError, 'unknown opening view|explicit camera-visible view'):
                check_artifact(self.art['assets'],'assets',self.art,self.cfg)

    def test_simple_visible_reference_inherits_and_absent_profile_keeps_legacy(self):
        self.assertNotIn('split_visibility',self.shot['asset_bindings'][0])
        self.assertIn('CHAR001.default.front',self.packet(1000)[1])
        del self.cfg['production']['frame_contract']
        _, keys = self.packet(1000)
        self.assertTrue({'PROP001.default.front','PROP001.default.back'} <= keys)
