"""Named speaker, timing, cut and occlusion checks on the structured renderer."""
import json
import unittest

from video_flow.contracts import FlowError
from tests import test_dynamic_delivery as fixtures
from video_flow.delivery_validation import MANIFEST_PATH, file_hash, verify_package
from video_flow.dynamic_prompts import render_dynamic
from video_flow.voice_handoff import render_dynamic_voices

class ScopedEdits(unittest.TestCase):
    def segment(self, continuous):
        n = 1 if continuous else 2
        spans=[{'span_id':f'P{x}','shot_id':f'S{x}'} for x in range(1,n+1)]
        timeline=[{'span_id':s['span_id'],'local_start_ms':i*1000,'local_end_ms':(i+1)*1000} for i,s in enumerate(spans)]
        refs=[dict(s, planned_slot=i+1, asset_kind='board', reference_key=f'B{i}', canonical_name=f'图{i}',
                   shot_size='中景', camera_position='平视') for i,s in enumerate(spans)]
        return {'video_id':'V1','source_spans':spans,'timeline':timeline,
                'generation_style':'continuous_take' if continuous else 'multi_shot'}, refs

    def render(self, actions, cut=None, strict=True):
        seg, refs=self.segment(len(actions)==1)
        lines=[dict(row,action=a,camera='跟拍',sound='现场声') for row,a in zip(seg['timeline'],actions)]
        if cut: lines[0]['transition']=cut
        mode={'supports_audio':True}
        if strict: mode['frame_contract']='scoped_v1'
        return render_dynamic({'timeline':lines},seg,refs,mode)['prompt'],seg

    def test_single_shot_natural_occlusion_and_negative_allowed_positive_cut_blocked(self):
        for a in ['树叶遮挡镜头，人物继续向前。','摄影机不硬切，随孩子前行。','本镜避免使用硬切。','妈妈说：“要硬切吗？”']:
            self.assertIn(a,self.render([a])[0])
        for a in ['妈妈推门后硬切到孩子。','不要硬切，但在拍手后跳切。','镜头切到厨房。','留声后画面切至厨房。']:
            with self.assertRaisesRegex(FlowError,'cannot contain cuts'): self.render([a])

    def test_multishot_requires_an_actual_edit_with_cue(self):
        for cue in ['身影遮挡镜头。','不要硬切。','硬切。']:
            with self.assertRaisesRegex(FlowError,'cue and cut type'): self.render(['起身。','落座。'],cue)
        self.assertIn('身影掠过时遮挡转场',self.render(['起身。','落座。'],'身影掠过时遮挡转场。')[0])
        self.assertIn('硬切',self.render(['起身。','落座。'],'坐稳后硬切。')[0])

    def test_speaker_and_span_both_must_match_with_duplicate_text(self):
        cue=dict(cue_id='01',speaker_id='妈妈',span_id='P1',text='好。')
        prompt,seg=self.render(['妈妈轻声说：“好。”','孩子答：“好。”'],'手停时硬切。')
        self.assertEqual(prompt,render_dynamic_voices(prompt,[],[cue,dict(cue,cue_id='02',speaker_id='孩子',span_id='P2')],scoped_segment=seg))
        for cues in [[dict(cue,span_id='P2')],[dict(cue,speaker_id='孩子')],[cue,dict(cue,cue_id='02')]]:
            with self.assertRaisesRegex(FlowError,'speaker/span/quote'): render_dynamic_voices(prompt,[],cues,scoped_segment=seg)
        wrong,_=self.render(['妈妈沉默，孩子问：“好。”','妈妈说：“好。”'],'门合时硬切。')
        with self.assertRaisesRegex(FlowError,'speaker/span/quote'): render_dynamic_voices(wrong,[],[cue],scoped_segment=seg)

    def test_historical_profile_does_not_reinterpret_old_prose(self):
        with self.assertRaisesRegex(FlowError,'cannot contain cuts'): self.render(['落叶遮挡镜头。'],strict=False)
        prompt,_=self.render(['妈妈沉默，孩子说：“好。”'])
        self.assertEqual(prompt,render_dynamic_voices(prompt,[],[dict(cue_id='1',speaker_id='妈妈',text='好。')]))

    def test_portable_package_rechecks_exact_speaker_after_export(self):
        fixture = fixtures.DynamicDeliveryTests(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.config['frame_contract'] = 'scoped_v1'
        cue = dict(cue_id='DX1', speaker_id='妈妈', text='好。', video_ids=['V001'], span_id='V001-S001')
        fixture.artifacts['voice_handoff'] = {'voices': [], 'cues': [cue]}
        first = fixture.artifacts['video_prompts']['items'][0]
        first['prompt'] = first['prompt'].replace('人物连续行动。','妈妈说：“好。”', 1)
        self.assertTrue(fixture.export()['validation']['passed'])
        self.assertTrue(verify_package(fixture.output)['passed'])
        manifest = fixture.manifest()
        item = manifest['segments'][0]
        file = fixture.output/item['prompt_path']
        file.write_text(file.read_text(encoding='utf-8-sig').replace('妈妈说','孩子说'),encoding='utf-8-sig')
        row = next(r for r in manifest['files'] if r['path'] == item['prompt_path'])
        # Updating ordinary integrity metadata must not hide a wrong speaker.
        row.update(sha256=file_hash(file), size=file.stat().st_size)
        (fixture.output/MANIFEST_PATH).write_text(json.dumps(manifest,ensure_ascii=False),encoding='utf-8')
        with self.assertRaisesRegex(FlowError,'speaker/span/quote'):
            verify_package(fixture.output)
