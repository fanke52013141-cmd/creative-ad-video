"""Compile compact, reference-first prompts from reviewed production slices."""
from __future__ import annotations

import re

from .contracts import require, text
from . import delivery_cues

_TAG = re.compile(r'[@＠]|\{\{|\}\}|[\r\n]|\[说话人[：:]|【|】')
_CUT = re.compile(r'硬切|直切|跳切|叠化|溶解|遮挡|匹配切|甩镜|闪切|淡入|淡出|切至|切到|转场至|划像|划变|擦除|切换至|cut\b|dissolve|wipe', re.I)

# The legacy matcher is kept for old locked profiles. In the scoped contract a
# leaf crossing the lens, natural dissolution, or a *negated* cut is not an edit.
_EDIT = re.compile(r'硬切|直切|跳切|闪切|匹配切|(?:遮挡|甩镜|遮幅|擦除|划变|划像)转场|'
                   r'叠化(?:至|到|转场)|溶解(?:至|到|转场)|淡(?:入|出)(?:下一镜|转场)|'
                   r'(?:镜头|画面|摄影机)切到|切至|切换至|切到(?:下一镜|近景|远景|中景|特写|全景|反打|另一)|'
                   r'\b(?:hard cut|jump cut|match cut|cut to|dissolve to|wipe to)\b', re.I)
_NEGATED = re.compile(r'(?:不(?:做|用|要|能|可|是|必|应)?|勿|无(?:需)?|禁止|取消|避免|并非|'
                      r'\b(?:no|not|without|avoid)(?:\s+(?:a|the))?)(?:进行|使用|采用|出现|安排)?\s*$', re.I)
_QUOTES = re.compile(r'“[^”]*”|「[^」]*」|"[^"]*"')


def explicit_edits(value):
    value = _QUOTES.sub('', value)
    return [m for m in _EDIT.finditer(value) if not _NEGATED.search(value[:m.start()])]


def motivated_edit(value):
    for edit in explicit_edits(value):
        # An edit name alone (e.g. "硬切。") doesn't state *when* it is used.
        if re.search(r'[一-龥A-Za-z0-9]', value[:edit.start()] + value[edit.end():]):
            return True
    return False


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



_MORE_EDGE_EDIT = re.compile(r'甩镜接切|滚转接切|倒影接切|前景遮挡隐切|淡出淡入|'
                             r'切换到(?:下一个场景|另一|下镜)|切镜至')


def no_authored_cut(action, motion=''):
    def extra_edits(value):
        unquoted = _QUOTES.sub('', value)
        return any(not _NEGATED.search(unquoted[:match.start()]) for match in _MORE_EDGE_EDIT.finditer(unquoted))

    return (not (explicit_edits(action) or explicit_edits(motion) or extra_edits(action) or extra_edits(motion))
            and not any(tag in action or tag in motion
                        for tag in ('出镜：', '切点：', '接镜：', '开场承接：', '收尾动作：')))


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
    authored_edges = 'transition_edges' in segment
    cues = segment.get('locked_cues')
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
        suffix = delivery_cues.native_suffix(cues, planned['span_id']) if cues is not None else ''
        require(cues is None or delivery_cues.SOUND_TAG not in action, 'locked native sound is compiled automatically')
        require(text(row.get('sound')), 'sound review note required')
        framing = _inline(frame.get('shot_size'), 'shot_size')
        position = _inline(frame.get('camera_position'), 'camera_position')
        strict = authored_edges or mode.get('frame_contract') == 'scoped_v1'
        if continuous:
            contains_edit = bool(explicit_edits(action) or explicit_edits(motion)) if strict else bool(_CUT.search(action + motion))
            require(not contains_edit, 'continuous take cannot contain cuts')
            motion = '一镜到底·' + motion
        title = f'【{when}｜分镜{i+1}｜{framing}·{position}·{motion}】'
        transition = row.get('transition')
        if authored_edges:
            from .transition_routing import row_parts
            prefix, ending, expected_transition = row_parts(segment, planned['span_id'])
            require(not transition or (expected_transition and transition == expected_transition),
                    'worker cannot add/replace an approved transition')
            # Source-scoped author text must not introduce a second cut.
            require(no_authored_cut(action, motion), 'worker action/camera may not add an unapproved transition')
            if ending and not expected_transition:
                require(no_authored_cut(ending.removeprefix('收尾动作：')), 'post handoff cannot issue a generation cut')
            require(no_authored_cut(prefix.removeprefix('接镜：').removeprefix('开场承接：')),
                    'incoming shot cue cannot issue a second cut')
            action = prefix + action + suffix
            if ending:
                action += ('' if action.endswith(('。', '！', '？', '”', '…', '!', '?', '.')) else '。') + ending
        elif i+1 < len(spans) and spans[i]['shot_id'] != spans[i+1]['shot_id']:
            transition = _inline(transition, 'transition')
            has_cue = motivated_edit(transition) if strict else _CUT.search(transition) and len(transition) > 2
            require(has_cue, 'transition needs a cue and cut type')
            action += suffix
            action += ('' if action.endswith(('。', '！', '？', '”', '…', '!', '?', '.')) else '。') + transition
        else:
            require(not transition, 'unexpected cut after final shot or within one take')
            if not authored_edges:
                action += suffix
        body.append(title + action)
    prompt = '\n'.join(header) + '\n\n' + '\n'.join(body) + '\n'
    if cues is not None:
        delivery_cues.check_prompt(prompt, segment, cues)
    require('prompt' not in candidate or candidate['prompt'] == prompt,
            'rendered prompt differs from structured candidate')
    return dict(candidate, prompt_style='dynamic', prompt=prompt, storyboard_declarations=declarations,
                references=references, audio_delivery='native')
