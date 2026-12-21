"""Generate rigid candidate.template.json skeletons so subagents fill fields instead of improvising schemas."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from .storage import write


def _v02_story_template(packet):
    brief = packet['inputs'].get('brief', {})
    total_ms = int(round(float(brief.get('duration_seconds', 10)) * 1000))
    dynamic = packet.get('production', {}).get('production', {}).get('prompt_style') == 'dynamic'
    tpl = {
        'schema_version': '0.2.0',
        'task_id': packet['task_id'],
        'type': 'story',
        'items': [
            {
                'id': 'SC001',
                'location': '<必填: 具体地点>',
                'time': '<必填: 具体时间/光线时段>',
                'characters': ['<必填: 出场角色名>'],
                'scene_goal': '<必填: 本场叙事目标>',
                'action': '<必填: 本场可见动作与变化>',
                'duration_ms': total_ms,
                'dialogue': [],
                'narration': '',
            }
        ],
    }
    if dynamic:
        tpl['transition_intents'] = []
    return tpl


def _v02_style_template(packet):
    return {
        'schema_version': '0.2.0',
        'task_id': packet['task_id'],
        'type': 'style',
        'items': [
            {
                'id': 'LIGHT',
                'axis': 'lighting',
                'rule': '<必填: 光影与色温硬规则>',
                'story_reason': '<必填: 服务叙事的动机>',
            },
            {
                'id': 'COLOR',
                'axis': 'palette',
                'rule': '<必填: 色彩与材质约束>',
                'story_reason': '<必填: 服务叙事的动机>',
            },
        ],
    }


def _v02_storyboard_template(packet):
    story = packet['inputs'].get('story', {})
    brief = packet['inputs'].get('brief', {})
    style = packet['inputs'].get('style', {})
    production = packet.get('production', {}).get('production', {})
    dynamic = production.get('prompt_style') == 'dynamic'
    scoped = production.get('frame_contract') == 'scoped_v1'
    source_shot_limit = production.get('source_shot_max_duration_ms')
    scenes = story.get('items', [])
    items = []
    for idx, sc in enumerate(scenes, 1):
        duration = sc.get('duration_ms', 4000)
        # A long scene needs authored shots, not a misleading capped duration.
        if source_shot_limit is not None and duration > source_shot_limit:
            duration = None
        shot = {
            'id': f'S{idx:03d}',
            'order': idx,
            'scene_id': sc['id'],
            'beat': '<必填: 本镜核心节拍>',
            'action': '<必填: 本镜可见动作过程>',
            'start_state': '<必填: t=0 画面起始状态>',
            'end_state': '<必填: 镜头结束状态>',
            'duration_ms': duration,
            'shot_size': '<必填: 景别，如中景/近景/特写>',
            'camera_position': '<必填: 机位，如平视/低角度/侧面>',
            'primary_camera_motion': '<必填: 主运镜，如固定/轻推/跟移>',
            'axis': '<必填: 轴线与空间方位锁定>',
            'cut_motivation': '<必填: 剪辑切点动机>',
            'lighting': '<必填: 本镜光线描述>',
            'sound': '<必填: 对白、环境声与同步音效>',
            'asset_bindings': [
                {
                    'asset_id': 'SPACE001',
                    'state_id': 'default',
                    'purpose': '<必填: 本镜中该资产的作用>',
                    'start_state': '<必填: 入点状态>',
                    'end_state': '<必填: 出点状态>',
                    **({'visible_in_first_frame': True} if dynamic else {}),
                }
            ],
        }
        items.append(shot)
    tpl = {
        'schema_version': '0.2.0',
        'task_id': packet['task_id'],
        'type': 'storyboard',
        'items': items,
    }
    if scoped:
        tpl['frame_rule_scope'] = {
            # Null is an intentional non-submittable template value. Explicitly
            # choose all, [shot IDs], {shot ID: [source-start ms]}, or [].
            'brief': {str(i): None for i in range(len(brief.get('constraints', [])))},
            'style': {row['id']: None for row in style.get('items', [])},
        }
    if dynamic:
        tpl['transition_edges'] = []
    return tpl


def _v02_assets_template(packet):
    storyboard = packet['inputs'].get('storyboard', {})
    by_asset = {}
    states_by_asset = defaultdict(lambda: defaultdict(list))
    shots_by_asset = defaultdict(list)
    views_by_asset_state = defaultdict(set)
    for shot in storyboard.get('items', []):
        sid = shot['id']
        for bind in shot.get('asset_bindings', []):
            aid = bind['asset_id']
            stid = bind['state_id']
            by_asset.setdefault(aid, True)
            if sid not in shots_by_asset[aid]:
                shots_by_asset[aid].append(sid)
            if sid not in states_by_asset[aid][stid]:
                states_by_asset[aid][stid].append(sid)
            if bind.get('first_frame_view'):
                views_by_asset_state[(aid, stid)].add(bind['first_frame_view'])
            if bind.get('supplemental_view'):
                views_by_asset_state[(aid, stid)].add(bind['supplemental_view'])

    def guess_kind(aid):
        up = aid.upper()
        if up.startswith('CHAR'):
            return 'character'
        if up.startswith('SPACE') or up.startswith('SCENE') or up.startswith('LOC'):
            return 'space'
        return 'prop'

    items = []
    for aid in by_asset:
        kind = guess_kind(aid)
        states = []
        reqs = []
        for stid, sids in states_by_asset[aid].items():
            states.append({'state_id': stid, 'description': '<必填: 该状态的外观/陈设说明>', 'shot_ids': sids})
            views = sorted(views_by_asset_state.get((aid, stid), ())) or (['front'] if kind != 'space' else ['wide'])
            for view in views:
                reqs.append({
                    'reference_key': f'{aid}.{stid}.{view}',
                    'state_id': stid,
                    'view': view,
                    'required': True,
                    'coverage_policy': 'independent',
                })
        items.append({
            'id': aid,
            'kind': kind,
            'display_name': f'<必填: {aid} 中文正式名>',
            'description': '<必填: 资产完整视觉描述>',
            'continuity_rules': '<必填: 跨镜连续性锁定规则>',
            'invariant_features': ['<必填: 不可变核心视觉特征>'],
            'shot_ids': shots_by_asset[aid],
            'states': states,
            'media_requirements': reqs,
        })
    return {
        'schema_version': '0.2.0',
        'task_id': packet['task_id'],
        'type': 'assets',
        'items': items,
    }


def _v02_edit_sound_template(packet):
    storyboard = packet['inputs'].get('storyboard', {})
    items = []
    for idx, shot in enumerate(storyboard.get('items', []), 1):
        items.append({
            'id': f'ED{idx:03d}',
            'shot_id': shot['id'],
            'picture_cut': shot.get('cut_motivation') or '<必填: 画面切点说明>',
            'sound': shot.get('sound') or '<必填: 对白、环境声与同步音效>',
            'motivation': '<必填: 声画剪辑动机>',
        })
    return {
        'schema_version': '0.2.0',
        'task_id': packet['task_id'],
        'type': 'edit_sound',
        'items': items,
    }


def _v02_video_prompt_template(packet):
    fanout = packet['fanout']
    segment = fanout['spec']['segment']
    dynamic = packet.get('production', {}).get('production', {}).get('prompt_style') == 'dynamic'
    has_edges = 'transition_edges' in segment
    timeline = []
    for row in segment['timeline']:
        entry = {'local_start_ms': row['local_start_ms'], 'local_end_ms': row['local_end_ms']}
        if 'padding_id' in row:
            entry['padding_id'] = row['padding_id']
        else:
            entry['span_id'] = row['span_id']
            entry['action'] = '<必填: 镜头动作发展、情绪台词与同步反应（不复述首帧静态外形）>'
            entry['camera'] = '<必填: 主运镜>'
            entry['sound'] = '<必填: 复核用同步声画说明>'
            if dynamic and not has_edges:
                entry['transition'] = ''
        timeline.append(entry)
    return {
        'schema_version': '0.2.0',
        'task_id': packet['task_id'],
        'type': 'video_prompt',
        'item': fanout['item'],
        'video_id': segment['video_id'],
        'mode': segment['mode'],
        'duration_ms': segment['generation_duration_ms'],
        'references': fanout['references'],
        'global_setting': '<必填: 本段画面风格与基调复核说明>',
        'timeline': timeline,
        'audio': '<必填: 本段整体声画复核摘要>',
        'constraints': '<必填: 本段硬性约束>',
    }


def _review_template(packet):
    target_name = packet['review_target']
    target = packet['inputs'][target_name]
    coverage = [x.get('id') or x.get('item') for x in target.get('items', [])]
    tpl = {
        'task_id': packet['task_id'],
        'type': 'review',
        'target_sha256': packet['input_hashes'][target_name],
        'verdict': '<必填: pass 或 revise>',
        'coverage': coverage,
        'issues': [],
        'criteria': [
            {'name': c, 'score': 0, 'evidence': '待补'}
            for c in packet.get('review_criteria', [])
        ],
    }
    if packet.get('schema_version'):
        tpl['schema_version'] = packet['schema_version']
    if packet.get('review_protocol') == 'item-evidence-v1' and target.get('type') == 'media':
        tpl['observations'] = [
            {
                'target_id': row['item'],
                'media_sha256': row['sha256'],
                'observation': '待补',
            }
            for row in target.get('items', [])
        ]
    return tpl


def _v01_template(packet):
    kind = packet['artifact_type']
    if kind == 'media_item':
        return {
            'task_id': packet['task_id'],
            'type': 'media_item',
            'item': packet['fanout']['item'],
            'file': packet['fanout']['target_file'],
            'sha256': 'auto',
            'prompt': '<必填: 生图完整提示词>',
        }
    if kind == 'video_prompt':
        return {
            'task_id': packet['task_id'],
            'type': 'video_prompt',
            'item': packet['fanout']['item'],
            'shot_id': packet['fanout'].get('shot_id', ''),
            'prompt': '<必填: 镜头视频提示词>',
            'camera': '<必填: 运镜>',
            'sound': '<必填: 声画>',
        }
    return {
        'task_id': packet['task_id'],
        'type': kind,
        'items': [{'id': 'ITEM001'}],
    }


def build_candidate_template(packet):
    """Build a rigid, pre-populated JSON skeleton matching the exact task contract."""
    if packet.get('review_target'):
        return _review_template(packet)
    if packet.get('schema_version') == '0.2.0':
        kind = packet['artifact_type']
        if kind == 'story':
            return _v02_story_template(packet)
        if kind == 'style':
            return _v02_style_template(packet)
        if kind == 'storyboard':
            return _v02_storyboard_template(packet)
        if kind == 'assets':
            return _v02_assets_template(packet)
        if kind == 'edit_sound':
            return _v02_edit_sound_template(packet)
        if kind == 'video_prompt':
            return _v02_video_prompt_template(packet)
        if kind == 'media_item':
            return {
                'schema_version': '0.2.0',
                'task_id': packet['task_id'],
                'type': 'media_item',
                'item': packet['fanout']['item'],
                'file': packet['fanout']['target_file'],
                'sha256': 'auto',
                'prompt': '<必填: 优先直接运行 prepare-media 自动生成本文件>',
                'model': 'codex-image',
                'quality': 'standard',
            }
        if kind == 'production_plan':
            return {
                'schema_version': '0.2.0',
                'task_id': packet['task_id'],
                'type': 'production_plan',
                'segments': [],
                'boards': [],
                'items': [],
            }
    return _v01_template(packet)


def write_candidate_template(run, packet) -> Path:
    """Write tasks/<task_id>.template.json outside work/<task_id>/ so audit stays spotless."""
    path = Path(run) / 'tasks' / f"{packet['task_id']}.template.json"
    write(path, build_candidate_template(packet))
    return path
