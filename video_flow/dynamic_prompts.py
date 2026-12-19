"""Compile compact, reference-first prompts from reviewed production slices."""
from __future__ import annotations

import re

from .contracts import require, text

_TAG = re.compile(r'[@＠]|\{\{|\}\}|[\r\n]|\[说话人[：:]|【|】')
_CUT = re.compile(r'硬切|直切|跳切|叠化|溶解|遮挡|匹配切|甩镜|闪切|淡入|淡出|切至|切到|转场至|划像|划变|擦除|切换至|cut\b|dissolve|wipe', re.I)


def _inline(value, field):
    require(text(value) and not _TAG.search(value), f'{field}: expected inline text without tags or speaker blocks')
    return value.strip()


def _declarations(segment, references, template):
    spans = segment['source_spans']
    require(len(references) >= len(spans), 'missing first frame')
    header, extras, declarations = [], [], []
    for n, ref in enumerate(references, 1):
        require(ref['planned_slot'] == n, 'non-contiguous reference slots')
        tag = template.format(slot=n)
        if n <= len(spans):
            span = spans[n-1]
            require(ref['asset_kind'] == 'board' and ref.get('span_id') == span['span_id']
                    and ref.get('shot_id') == span['shot_id'], 'first frame does not match timeline')
            declarations.append({key: ref[key] for key in
                                 ('shot_id', 'reference_key', 'planned_slot', 'canonical_name')})
            header.append(f'分镜{n}{tag}')
        else:
            require(ref['asset_kind'] in ('character', 'prop'), 'unexpected supplemental image')
            extras.append(_inline(ref.get('display_name'), 'asset name') + tag)
    require(len({r['reference_key'] for r in references}) == len(references), 'duplicate reference')
    lines = ['，'.join(header)]
    if extras:
        lines.append('，'.join(extras))
    return lines, declarations


def render_dynamic(candidate, segment, references, mode):
    """The action carries synchronized speech and sound. Metadata stays off-screen."""
    timeline = candidate.get('timeline')
    require(isinstance(timeline, list) and len(timeline) == len(segment['timeline']),
            'prompt timeline coverage mismatch')
    require(mode.get('supports_audio'), 'dynamic prompts require native audio support')
    header, declarations = _declarations(segment, references, mode.get('image_tag_template', '@图片{slot}'))
    spans = segment['source_spans']
    index = {span['span_id']: i for i, span in enumerate(spans)}
    continuous = segment.get('generation_style') == 'continuous_take'
    require(not continuous or len(spans) == 1, 'a continuous take must be one shot')
    body = []
    for row, planned in zip(timeline, segment['timeline']):
        require(isinstance(row, dict) and all(row.get(k) == planned.get(k) for k in
                ('local_start_ms', 'local_end_ms', 'span_id', 'padding_id')), 'timeline differs from production plan')
        when = f"{planned['local_start_ms']/1000:g}–{planned['local_end_ms']/1000:g}秒"
        if planned.get('padding_id'):
            require(not row.get('transition'), 'padding cannot cut')
            body.append(f'【{when}｜补时】保持结束姿态，不新增动作或对白。')
            continue
        i = index[planned['span_id']]
        frame = references[i]
        action = _inline(row.get('action'), 'action')
        motion = _inline(row.get('camera'), 'camera')
        require(text(row.get('sound')), 'sound review note required')
        framing = _inline(frame.get('shot_size'), 'shot_size')
        position = _inline(frame.get('camera_position'), 'camera_position')
        if continuous:
            require(not _CUT.search(action + motion), 'continuous take cannot contain cuts')
            motion = '一镜到底·' + motion
        title = f'【{when}｜分镜{i+1}｜{framing}·{position}·{motion}】'
        transition = row.get('transition')
        if i+1 < len(spans) and spans[i]['shot_id'] != spans[i+1]['shot_id']:
            transition = _inline(transition, 'transition')
            require(_CUT.search(transition) and len(transition) > 2, 'transition needs a cue and cut type')
            action += ('' if action.endswith(('。', '！', '？', '”', '…', '!', '?', '.')) else '。') + transition
        else:
            require(not transition, 'unexpected cut after final shot or within one take')
        body.append(title + action)
    prompt = '\n'.join(header) + '\n\n' + '\n'.join(body) + '\n'
    require('prompt' not in candidate or candidate['prompt'] == prompt,
            'rendered prompt differs from structured candidate')
    return dict(candidate, prompt_style='dynamic', prompt=prompt, storyboard_declarations=declarations,
                references=references, audio_delivery='native')
