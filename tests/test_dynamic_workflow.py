"""Dynamic workflow regression tests. No provider calls or creative verdicts."""
from pathlib import Path
from copy import deepcopy
import tempfile
import unittest

from tests import test_v02_pipeline as legacy
from video_flow import engine
from video_flow.contracts import FlowError
from video_flow.delivery_validation import verify_package
from video_flow.production_runtime import plan_from_inputs, queue
from video_flow.prompts import validate_and_render
from video_flow.voice_handoff import render_dynamic_voices


def dynamic_candidate(packet):
    spec = packet['fanout']['spec']
    segment = spec['segment']
    timeline = []
    beats = ['妈妈推门，门锁轻响。', '孩子闻声停下笔。', '妈妈压低声音问：“写完了吗？”',
             '孩子摇头，往旁边挪了挪。', '妈妈从口袋摸出一支笔。', '孩子把练习本推过去。']
    for i, row in enumerate(segment['timeline']):
        line = dict(row, action=beats[i], camera='固定', sound='随动作同步，禁止旁白复述')
        if i < len(segment['timeline']) - 1:
            line['transition'] = '动作落点硬切。'
        timeline.append(line)
    return dict(type='video_prompt', schema_version='0.2.0', item=spec['item'],
                video_id=segment['video_id'], mode=segment['mode'],
                duration_ms=segment['generation_duration_ms'],
                references=packet['fanout']['references'], timeline=timeline)


def run_fixture(base, configure=None):
    case = legacy.V02PipelineTests()
    case.prepare(base, dynamic=True)
    for shot in case.fixtures['storyboard']['items']:
        shot.update(shot_size='中景', camera_position='平视')
        for binding in shot['asset_bindings']:
            binding['visible_in_first_frame'] = not binding['asset_id'].startswith('PROP')
    for asset in case.fixtures['assets']['items']:
        if asset['kind'] == 'prop':
            asset['display_name'] = '铅笔'
    if configure is not None:
        configure(case)
    case.plan_candidate = lambda packet: plan_from_inputs(packet['inputs'], packet['production'])
    case.prompt_candidate = dynamic_candidate
    case.advance()
    output = base/'delivery'
    engine.package(case.run, format='external-production', out=output)
    return case, output


class DynamicFlow(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as temp:
            case, output = run_fixture(Path(temp))
            self.assertTrue(verify_package(output)['passed'])
            self.assertEqual(12, sum(p['stage'] == 'board_media' for p in case.packets))
            prompts = [p for p in case.packets if p['stage'] == 'video_prompts']
            self.assertEqual(2, len(prompts))
            for packet in prompts:
                segment = packet['fanout']['spec']['segment']
                folder = output/'分镜板'/segment['video_id']
                files = list(folder.glob('*.txt'))
                self.assertEqual([segment['video_id'] + '_视频提示词.txt'], [f.name for f in files])
                self.assertEqual(7, len(list(folder.glob('*.png'))))
                prompt = files[0].read_text(encoding='utf-8-sig')
                header, body = prompt.split('\n\n', 1)
                self.assertTrue(header.startswith('分镜1@图片1，分镜2@图片2'))
                self.assertIn('铅笔@图片7', header)
                self.assertNotIn('合成人物', header)
                self.assertEqual(5, body.count('硬切'))
                self.assertNotIn('@', body)
                self.assertNotIn('旁白复述', body)
                self.assertIn('妈妈压低声音问：“写完了吗？”', body)
                self.assertNotIn('Stable', body)
                candidate = dynamic_candidate(packet)
                spec = dict(packet['fanout']['spec'], references=candidate['references'])
                mode = dict(prompt_style='dynamic', supports_audio=True)
                for change in [dict(action='@图片1，妈妈推门'), dict(action='{{ref:SB001}}'),
                               dict(transition=''), dict(transition='切镜'), dict(camera='')]:
                    broken = deepcopy(candidate)
                    broken['timeline'][0].update(change)
                    with self.assertRaises(FlowError):
                        validate_and_render(broken, spec, mode)

    def test_vertical_opening_frame(self):
        row = {'fanout': {'mode': 'per_board', 'source': 'production_plan', 'default_size': '1280x720'}}
        inputs = {'brief': {'distribution': 'vertical'},
                  'production_plan': {'boards': [{'board_id': 'SB001', 'panels': [{}]}]}}
        config = {'production': {'prompt_style': 'dynamic'}}
        self.assertEqual(queue(row, inputs, config)[0]['size'], '720x1280')

    def test_inline_voice(self):
        prompt = '分镜1@图片1\n\n【0–4秒｜分镜1｜近景·平视·固定】妈妈轻声问：“写完了吗？”\n'
        voices = [dict(voice_id='A', speaker_id='妈妈')]
        cues = [dict(cue_id='1', voice_id='A', speaker_id='妈妈', text='写完了吗？')]
        rendered = render_dynamic_voices(prompt, voices, cues)
        self.assertEqual('分镜1@图片1\n妈妈@声音1\n\n' + prompt.split('\n\n')[1], rendered)
        self.assertEqual(prompt, render_dynamic_voices(prompt, [], []))
        with self.assertRaises(FlowError):
            render_dynamic_voices(prompt, voices, [dict(cues[0], text='不在正文里')])
        with self.assertRaises(FlowError):
            render_dynamic_voices(prompt, voices, [dict(cues[0], speaker_id='孩子')])
