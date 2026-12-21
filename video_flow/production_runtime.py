"""v0.2 production behavior, isolated from the legacy protocol."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
from pathlib import Path
from .contracts import require, artifact_check, media_item_check
from .storage import read, inside, digest
from . import delivery_cues
from .frame_scope import binding_view, declared_frame_times, frame_camera_position, frame_rules, scoped


def materialize_workflow(workflow, production=False, *, dynamic=False, preset='strict'):
    result = deepcopy(workflow)
    rows = []
    for row in result['stages']:
        if row.pop('production_only', False) and not production:
            continue
        override = row.pop('production', {})
        if production:
            row.update(override)
        extra = row.pop('dynamic_criteria', [])
        if production and dynamic and extra:
            row['criteria'] = [*row['criteria'], *extra]
        if production and preset == 'standard' and row['id'] in ('style_review', 'video_prompts_review'):
            row['human_gate'] = False
        rows.append(row)
    result['stages'] = rows
    if production:
        result['version'] = '0.2.0'
        result['delivery_level'] = 'external_production_package'
        result['workflow_preset'] = preset
    return result


def enabled(state):
    return state.get('version') == '0.2.0'


def bundle(run, state):
    # standard() verifies these files against state.standard_hashes before use.
    return read(inside(run, 'standard/production.json', True))


def mode_profile(config):
    mode = config['production']['selected_mode']
    profile = dict(config['platform']['modes'][mode], mode=mode)
    profile['prompt_style'] = config['production'].get('prompt_style', 'legacy')
    if 'segment_layout' in config['production']:
        profile['segment_layout'] = config['production']['segment_layout']
    if scoped(config['production']):
        profile['frame_contract'] = 'scoped_v1'
    return profile


def enrich_packet(packet, run, state):
    config = bundle(run, state)
    packet['schema_version'] = '0.2.0'
    packet['production'] = config
    if config['production'].get('prompt_style') == 'dynamic':
        packet['production_hint'] = {
            'story': '比较真实处境与叙事切口，再交分场故事。导入原稿时保留原文事实及对白。',
            'style': '先确定观众视角、信息揭示时点和表演基调，再确定美术和空间规则。',
            'storyboard': '写明各绑定 visible_in_first_frame。连贯问答共用 continuity_group，连续长镜用 continuous_take。',
            'assets': '核对全程身份状态及后入画的关键资产。只选择已批准的补充视图。',
            'edit_sound': '逐镜规划同步台词、音效和声音桥，另标片段间的后期衔接。',
            'production_plan': '使用 video_flow.production_runtime.plan_from_inputs(inputs, production) 生成提案并核对切点。',
            'board_media': '按切片起始时刻提交单张独立首帧，不拼板，不预演动作结果。',
            'video_prompts': '声明自动生成。action 只写变化与同步声画，camera 写运镜，sound 供复核。若任务带 transition_edges（含空数组），只写本镜动作，生成器会从批准接点自动落词；否则片内镜间沿用 transition。',
        }.get(packet.get('stage'), '按锁定任务及 review_criteria 检查实际产物。')
        if 'segment_layout' in config['production'] and packet.get('stage') in (
                'storyboard', 'storyboard_review', 'production_plan', 'production_plan_review'):
            packet['production_hint'] += (
                ' 四宫格按生成段审阅，每段含补时最多 30 秒。可同段生成的相邻镜填相同 generation_group，'
                '跨场保留真实 scene_id 和批准接点。独立生成须写 independent_reason。'
                '段首自动展示，可另标三处 quad_anchor。保留四格覆盖的全部短切，逐镜首帧不等于逐镜生成视频。')
        if delivery_cues.enabled(config['production']):
            if packet['stage'] in ('edit_sound', 'edit_sound_review'):
                packet['production_hint'] += (
                    ' 将已审剧本每句对白放进实际源镜的 dialogue_cues，例如 [{dialogue_index:1,'
                    'source_time_ms:1200}]，序号按该场景原文从 1 起。同源镜拆段时须填实际毫秒。'
                    ' 指定关键声响可写 sound_cues:[{text:可听内容,delivery:native 或 post,'
                    'source_time_ms:1200}]，后期必填时点。可选音色不代替原台词。')
            elif packet['stage'] == 'video_prompts':
                packet['production_hint'] += (
                    ' 按 packet.inputs.edit_sound.locked_cues 把说话人和精确的“原句”写到对应 span 的 action；'
                    '程序会自动追加锁定的同期音，后期声音不要写进生成正文。')
    return packet


def media_rows(artifacts):
    return [row for name in ('asset_media', 'board_media') for row in artifacts.get(name, {}).get('items', [])]


def resolve_references(keys, artifacts, run):
    available = {r.get('reference_key', r['item']): r for r in media_rows(artifacts)}
    require(len(keys) == len(set(keys)), 'duplicate reference keys')
    result = []
    for key in keys:
        require(key in available, f'missing accepted media reference: {key}')
        row = available[key]
        path = inside(run, row['file'], True)
        require(digest(path) == row['sha256'], f'reference hash mismatch: {key}')
        role = {'character': '人物外观与服装', 'space': '场景布局与光源', 'prop': '物品形制与状态', 'board': '镜序与构图参考'}[row['kind']]
        result.append({'reference_key': key, 'canonical_name': row['canonical_name'],
                       'file': row['file'], 'sha256': row['sha256'], 'media_revision': row['revision'],
                       'planned_slot': len(result)+1, 'role': role,
                       'asset_kind': row['kind']})
    return result


def board_canvas_size(panel_size, panel_count):
    """Stack 16:9 storyboard panels vertically without changing their cell size."""
    try:
        width, height = map(int, panel_size.split('x'))
    except (AttributeError, TypeError, ValueError):
        raise ValueError('board panel size must use WIDTHxHEIGHT') from None
    require(width > 0 and height > 0, 'board panel size must be positive')
    require(width * 9 == height * 16, 'each board panel must be 16:9')
    require(isinstance(panel_count, int) and panel_count > 0, 'board must contain at least one panel')
    return f'{width}x{height * panel_count}'


def queue(row, artifacts, config):
    source = artifacts[row['fanout']['source']]
    mode = row['fanout']['mode']
    if mode == 'media_requirements':
        rows = []
        for asset in source['items']:
            for requirement in asset['media_requirements']:
                require(requirement['coverage_policy'] == 'independent', 'scene_reference coverage not implemented; use independent media')
                # Optional references are not silently generated.
                if not requirement['required']:
                    continue
                rows.append({'item': requirement['reference_key'], 'kind': asset['kind'], 'asset': asset,
                             **requirement, 'size': row['fanout']['size_by_kind'][asset['kind']]})
        return rows
    if mode == 'per_board':
        dynamic = config['production'].get('prompt_style') == 'dynamic'
        vertical = artifacts.get('brief', {}).get('distribution') == 'vertical'
        size = row['fanout']['default_size']
        if dynamic and vertical:
            size = 'x'.join(reversed(size.split('x')))
        return [dict(
            board,
            item=board['board_id'],
            kind='board',
            size=size if dynamic else board_canvas_size(size, len(board['panels'])),
        ) for board in source['boards']]
    if mode == 'per_segment':
        return [{'item': 'PROMPT-' + segment['video_id'], 'kind': 'video_prompt', 'segment': segment,
                 'video_id': segment['video_id'], 'size': ''} for segment in source['segments']]
    raise ValueError('unknown production fanout mode: ' + mode)


def dynamic_references(spans, boards, artifacts, run, *, scoped_frames=False):
    """Put frames first in timeline order. Only add visual assets missing on entry."""
    by_span = {b['panels'][0]['span_id']: b for b in boards}
    bound = bound_storyboard(artifacts['storyboard'], artifacts['assets'])
    shots = {s['id']: s for s in bound['items']}
    assets = {a['id']: a for a in artifacts['assets']['items']}
    keys = [by_span[s['span_id']]['board_id'] for s in spans]
    supplements = dict.fromkeys(k for span in spans
                                for k in shots[span['shot_id']]['supplemental_reference_keys'])
    refs = resolve_references(keys + list(supplements), artifacts, run)
    media = {r['reference_key']: r for r in artifacts['asset_media']['items']}
    for span, ref in zip(spans, refs):
        shot = shots[span['shot_id']]
        ref.update(shot_id=span['shot_id'], span_id=span['span_id'],
                   shot_size=shot['shot_size'],
                   camera_position=(frame_camera_position(shot, span['source_start_ms'])
                                    if scoped_frames else shot['camera_position']),
                   role='分镜首帧')
    view_counts = Counter((media[ref['reference_key']]['asset_id'], media[ref['reference_key']]['state_id'])
                          for ref in refs[len(spans):])
    for ref in refs[len(spans):]:
        row = media[ref['reference_key']]
        asset = assets[row['asset_id']]
        label = asset['display_name']
        if len(asset['states']) > 1:
            label += '·' + row['state_id']
        if view_counts[(row['asset_id'], row['state_id'])] > 1:
            label += '·' + row['view']
        ref.update(asset_id=asset['id'], display_name=label)
    return refs


def opening_packet(spec, artifacts, run, result, *, scoped_frames=False):
    """Project a dynamic opening-image task, not the surrounding video segment."""
    plan = artifacts['production_plan']
    panel, = spec['panels']
    segment = next(s for s in plan['segments'] if s['video_id'] == spec['video_id'])
    span = next(s for s in segment['source_spans'] if s['span_id'] == panel['span_id'])
    shot = next(s for s in artifacts['storyboard']['items'] if s['id'] == span['shot_id'])
    at_start = span['source_start_ms'] == 0
    assets = {a['id']: a for a in artifacts['assets']['items']}
    keys, paired, opening_bindings = [], {}, []
    for binding in shot['asset_bindings']:
        asset_id, state_id = binding['asset_id'], binding['state_id']
        if scoped_frames:
            visible, view = binding_view(shot, binding, assets[asset_id], span['source_start_ms'])
        else:
            visible = not (at_start and binding.get('visible_in_first_frame') is False)
            view = binding.get('first_frame_view') if at_start else None
        if not visible:
            continue
        matched = [m['reference_key'] for m in assets[asset_id]['media_requirements']
                   if m['required'] and m['state_id'] == state_id
                   and m['reference_key'] in spec['reference_keys'] and (not view or m['view'] == view)]
        require(matched, f"{shot['id']}/{asset_id}: no accepted opening reference")
        keys.extend(matched)
        paired.setdefault(asset_id, set()).add(state_id)
        opening = {k: binding[k] for k in ('asset_id', 'state_id')}
        if at_start:
            opening['start_state'] = binding['start_state']
        if view:
            opening['first_frame_view'] = view
        opening_bindings.append(opening)
    keys = list(dict.fromkeys(keys))
    refs = resolve_references(keys, artifacts, run)
    result['storyboard'] = {'schema_version': '0.2.0', 'type': 'storyboard', 'items': [{
        **{k: shot[k] for k in ('id', 'order', 'scene_id', 'shot_size', 'axis', 'lighting')},
        'camera_position': (frame_camera_position(shot, span['source_start_ms'])
                            if scoped_frames else shot['camera_position']),
        'start_state': panel['composition'], 'asset_bindings': opening_bindings,
    }]}
    result['assets'] = dict(artifacts['assets'], items=[
        {**{k: a[k] for k in ('id', 'kind', 'display_name', 'invariant_features') if k in a},
         'states': [{k: t[k] for k in ('state_id', 'description') if k in t}
                    for t in a['states'] if t['state_id'] in paired[a['id']]],
         'media_requirements': [m for m in a['media_requirements'] if m['reference_key'] in keys]}
        for a in artifacts['assets']['items'] if a['id'] in paired
    ])
    result['asset_media'] = dict(artifacts['asset_media'], items=[
        r for r in artifacts['asset_media']['items'] if r.get('reference_key', r['item']) in keys
    ])
    board = dict(spec, reference_keys=keys, panels=[dict(panel, reference_keys=keys)])
    result['production_plan'] = {'schema_version': '0.2.0', 'type': 'production_plan',
                                 'segments': [{'video_id': spec['video_id'], 'scene_id': shot['scene_id'],
                                               'source_spans': [span], 'reference_keys': keys}],
                                 'boards': [board]}
    if scoped_frames:
        # A workflow may acquire new diagnostic inputs later. Never forward
        # an unprojected source to a still worker simply because it was added.
        result = {k: result[k] for k in ('brief', 'style', 'storyboard', 'assets', 'asset_media', 'production_plan') if k in result}
        result['asset_media'] = {'items': [{k: item[k] for k in
            ('item', 'reference_key', 'asset_id', 'state_id', 'view', 'canonical_name',
             'file', 'sha256', 'kind', 'revision', 'width', 'height') if k in item}
            for item in result['asset_media']['items']]}
        chosen = frame_rules(artifacts['storyboard'], artifacts.get('brief', {}),
                             artifacts.get('style', {}), shot['id'],
                             source_start_ms=span['source_start_ms'])
        if 'brief' in result:
            result['brief'] = {**{k: result['brief'][k] for k in ('schema_version', 'type', 'distribution', 'aspect_ratio', 'style')
                                  if k in result['brief']}, 'constraints': chosen['brief']}
        if 'style' in result:
            result['style'] = {**{k: result['style'][k] for k in ('schema_version', 'type') if k in result['style']},
                               'items': [{k: item[k] for k in ('id', 'axis', 'rule')} for item in chosen['style']]}
        return result, refs
    # Keep shot-facing constraints; the brief’s plot summary can reveal later events.
    if 'brief' in result:
        result['brief'] = {k: result['brief'][k] for k in ('schema_version', 'type', 'distribution', 'aspect_ratio', 'visual_style')
                           if k in result['brief']}
    if 'style' in result:
        result['style'] = {**{k: result['style'][k] for k in ('schema_version', 'type') if k in result['style']},
                           'items': [{k: item[k] for k in ('id', 'axis', 'rule') if k in item}
                                     for item in result['style']['items']]}
    return result, refs


def slice_packet(row, spec, artifacts, run, config):
    """Only the current board/segment, consumed assets and continuity context."""
    result = {key: deepcopy(value) for key, value in artifacts.items() if key in row['inputs']}
    refs = []
    if row['fanout']['mode'] == 'per_board' and config['production'].get('prompt_style') == 'dynamic':
        result, refs = opening_packet(spec, artifacts, run, result, scoped_frames=scoped(config['production']))
        require(len(refs) <= mode_profile(config)['max_images'], 'reference images exceed selected platform capacity')
        return result, refs
    if row['fanout']['mode'] in ('per_board', 'per_segment'):
        plan = artifacts['production_plan']
        if 'segment' in spec:
            segment = spec['segment']
            boards = [b for b in plan['boards'] if b['video_id'] == segment['video_id']]
            spans = segment['source_spans']
            keys = list(segment['reference_keys']) + [b['board_id'] for b in boards]
        else:
            boards = [spec]
            segment = next(s for s in plan['segments'] if s['video_id'] == spec['video_id'])
            span_ids = {panel['span_id'] for panel in spec['panels']}
            spans = [s for s in segment['source_spans'] if s['span_id'] in span_ids]
            keys = list(spec['reference_keys'])
        keys = list(dict.fromkeys(keys))
        dynamic = config['production'].get('prompt_style') == 'dynamic'
        if dynamic and 'segment' in spec:
            refs = dynamic_references(spans, boards, artifacts, run,
                                      scoped_frames=scoped(config['production']))
        else:
            refs = resolve_references(keys, artifacts, run)
        require(len(refs) <= mode_profile(config)['max_images'], 'reference images exceed selected platform capacity')
        shots = {s['shot_id'] for s in spans}
        result['storyboard'] = dict(artifacts['storyboard'], items=[s for s in artifacts['storyboard']['items'] if s['id'] in shots])
        board_view = result['storyboard']
        if 'transition_edges' in board_view:
            board_view['transition_edges'] = segment.get('transition_edges', [])
        # The writer still needs identities from the storyboard, even when
        # the first frame already shows them and no extra upload is needed.
        used_assets = set(keys)
        result['assets'] = dict(artifacts['assets'], items=[a for a in artifacts['assets']['items']
                              if any(m['reference_key'] in used_assets for m in a['media_requirements'])])
        upload_keys = {ref['reference_key'] for ref in refs}
        for name in ('asset_media', 'board_media'):
            if name in result:
                result[name] = dict(artifacts[name], items=[r for r in artifacts[name]['items'] if r.get('reference_key', r['item']) in upload_keys])
        if 'edit_sound' in result:
            local_sound = [r for r in artifacts['edit_sound']['items'] if r['shot_id'] in shots]
            if dynamic and 'transition_edges' in segment:
                # The picture edit and its story rationale stay with the editor;
                # the generator receives its own synchronization notes and handles.
                local_sound = [{k: r[k] for k in ('id', 'shot_id', 'sound') if k in r} for r in local_sound]
                result['edit_sound'] = {'items': local_sound}
            else:
                result['edit_sound'] = dict(artifacts['edit_sound'], items=local_sound)
        if 'segment' in spec:
            result.pop('story', None)
            if delivery_cues.enabled(config['production']):
                cues = delivery_cues.locked_cues(
                    delivery_cues.snapshot(artifacts['story'], artifacts['edit_sound']),
                    artifacts['storyboard']['items'], plan['segments'])
                result['edit_sound']['locked_cues'] = [c for c in cues if c['video_id'] == segment['video_id']]
        result['production_plan'] = {'schema_version': '0.2.0', 'type': 'production_plan', 'segments': [segment], 'boards': boards}
    else:
        result['assets'] = spec['asset']
    return result, refs


def plan_from_inputs(inputs, config):
    """Create a production proposal from the same locked inputs used by acceptance."""
    from .production_plan import build_production_plan
    production = config['production']
    bound = bound_storyboard(inputs['storyboard'], inputs['assets'])
    result = build_production_plan(bound, mode_profile(config),
                                   target_duration_ms=production.get('target_segment_duration_ms'),
                                   max_panels=production['board_max_panels'],
                                   prompt_style=production.get('prompt_style', 'legacy'),
                                   source_shot_limit=production.get('source_shot_max_duration_ms'))
    result['items'] = [dict(segment, id=segment['video_id']) for segment in result['segments']]
    return result


def check_artifact(candidate, kind, inputs, config):
    from .registry import registry_check, storyboard_check, story_check
    if kind == 'story':
        story_check(candidate, inputs)
        if config['production'].get('prompt_style') == 'dynamic':
            from .transition_contract import validate_story
            validate_story(candidate)
        else:
            require('transition_intents' not in candidate, 'transition_intents require the dynamic production profile')
    elif kind == 'storyboard':
        storyboard_check(candidate, inputs,
                         source_shot_limit=config['production'].get('source_shot_max_duration_ms'))
        if config['production'].get('prompt_style') == 'dynamic':
            from .transition_contract import validate_storyboard
            validate_storyboard(candidate, inputs['story'])
            if 'segment_layout' in config['production']:
                from .quad import check_shots
                check_shots(candidate['items'])
        else:
            require('transition_edges' not in candidate, 'transition_edges require the dynamic production profile')
        if scoped(config['production']):
            frame_rules(candidate, inputs['brief'], inputs['style'])
            for shot in candidate['items']:
                valid_times = {str(t) for t in shot.get('split_points_ms', [])}
                overrides = shot.get('split_camera_positions', {})
                if overrides:
                    require(set(overrides) <= {str(t) for t in declared_frame_times(shot) - {0}},
                            f"{shot['id']}: split_camera_positions names an undeclared cutpoint")
                    require(all(value.strip() for value in overrides.values()),
                            f"{shot['id']}: split_camera_positions requires a nonempty camera position")
                for binding in shot['asset_bindings']:
                    require(set(binding.get('split_visibility', {})) <= valid_times,
                            f"{shot['id']}: split_visibility names an undeclared cutpoint")
        if config['production'].get('prompt_style') == 'dynamic':
            for shot in candidate['items']:
                for bind in shot['asset_bindings']:
                    require(type(bind.get('visible_in_first_frame')) is bool,
                            f"{shot['id']}/{bind['asset_id']}: visible_in_first_frame required")
                    require(not bind.get('first_frame_view') or bind['visible_in_first_frame'],
                            f"{shot['id']}/{bind['asset_id']}: first_frame_view requires visibility")
                    if bind['visible_in_first_frame'] and bind.get('first_frame_view') and bind.get('supplemental_view'):
                        require(bind['first_frame_view'] != bind['supplemental_view'],
                                f"{shot['id']}/{bind['asset_id']}: a later view must differ from first_frame_view")
    elif kind == 'edit_sound' and delivery_cues.enabled(config['production']):
        artifact_check(candidate, kind, inputs)
        delivery_cues.locked_cues(delivery_cues.snapshot(inputs['story'], candidate), inputs['storyboard']['items'])
    elif kind == 'assets':
        registry_check(candidate, shot_ids=[s['id'] for s in inputs['storyboard']['items']])
        # Every binding must resolve to an explicit identity and state.
        assets = {a['id']: a for a in candidate['items']}
        for shot in inputs['storyboard']['items']:
            for bind in shot['asset_bindings']:
                require(bind['asset_id'] in assets, f"unknown asset binding in {shot['id']}")
                states = {s['state_id']:s for s in assets[bind['asset_id']]['states']}
                require(bind['state_id'] in states and shot['id'] in states[bind['state_id']]['shot_ids'], 'asset state binding mismatch')
                require(any(r['required'] and r['state_id'] == bind['state_id'] for r in assets[bind['asset_id']]['media_requirements']), 'bound asset state requires a reference image')
                if scoped(config['production']):
                    binding_view(shot, bind, assets[bind['asset_id']], 0)
                    for cutpoint in bind.get('split_visibility', {}):
                        binding_view(shot, bind, assets[bind['asset_id']], int(cutpoint))
                if config['production'].get('prompt_style') == 'dynamic' and bind.get('first_frame_view'):
                    require(any(r['required'] and r['state_id'] == bind['state_id'] and r['view'] == bind['first_frame_view']
                                for r in assets[bind['asset_id']]['media_requirements']),
                            f"{shot['id']}/{bind['asset_id']}: unknown first_frame_view")
    elif kind == 'production_plan':
        from .production_plan import validate_production_plan
        storyboard = bound_storyboard(inputs['storyboard'], inputs['assets'])
        validate_production_plan(candidate, storyboard, mode_profile(config),
                                 max_panels=config['production']['board_max_panels'],
                                 prompt_style=config['production'].get('prompt_style', 'legacy'),
                                 source_shot_limit=config['production'].get('source_shot_max_duration_ms'))
        require(candidate.get('items') == [dict(s, id=s['video_id']) for s in candidate['segments']], 'production_plan review items must mirror segments')
        if delivery_cues.enabled(config['production']):
            delivery_cues.locked_cues(delivery_cues.snapshot(inputs['story'], inputs['edit_sound']),
                                      storyboard['items'], candidate['segments'])
        if scoped(config['production']):
            assets_by_id = {a['id']: a for a in inputs['assets']['items']}
            shots_by_id = {s['id']: s for s in storyboard['items']}
            for segment in candidate['segments']:
                for span in segment['source_spans']:
                    shot = shots_by_id[span['shot_id']]
                    for bind in shot['asset_bindings']:
                        binding_view(shot, bind, assets_by_id[bind['asset_id']], span['source_start_ms'])
        known = {m['reference_key'] for a in inputs['assets']['items'] for m in a['media_requirements'] if m['required']}
        for segment in candidate['segments']:
            require(set(segment['reference_keys']) <= known, 'plan contains unknown reference key')
    else:
        artifact_check(candidate, kind, inputs)


def bound_storyboard(storyboard, assets):
    """Derive references from accepted identities/states, never free-form names."""
    result = deepcopy(storyboard)
    known = {a['id']: a for a in assets['items']}
    for shot in result['items']:
        refs, supplements = [], []
        for binding in shot['asset_bindings']:
            require(binding['asset_id'] in known, f"unknown asset in {shot['id']}")
            asset = known[binding['asset_id']]
            matching = [r for r in asset['media_requirements']
                        if r['state_id'] == binding['state_id'] and r['required']]
            refs.extend(r['reference_key'] for r in matching)
            later_view = (binding.get('visible_in_first_frame') is True and binding.get('first_frame_view')
                          and binding.get('supplemental_view'))
            if asset['kind'] in ('character', 'prop') and (
                    binding.get('visible_in_first_frame') is False or later_view):
                # Add a later arrival or an explicitly declared view of a visible item.
                view = binding.get('supplemental_view')
                choices = [r for r in matching if not view or r['view'] == view]
                require(choices, f"no approved view for {binding['asset_id']} in {shot['id']}")
                supplements.append(choices[0]['reference_key'])
        shot['supplemental_reference_keys'] = list(dict.fromkeys(supplements))
        shot['reference_keys'] = list(dict.fromkeys(refs))
    return result


def accept_item(candidate, task, run):
    from .media import inspect_image
    from .registry import canonical_filename
    spec = task['fanout']['spec']
    if task['artifact_type'] == 'video_prompt':
        from .prompts import validate_and_render
        spec = dict(spec, references=task['fanout']['references'])
        if delivery_cues.enabled(task['production']['production']):
            spec['segment'] = dict(spec['segment'], locked_cues=task['inputs']['edit_sound']['locked_cues'])
        normalized = validate_and_render(candidate, spec, mode_profile(task['production']))
        return dict(normalized, consumed_refs=task['fanout']['references'])
    media_item_check(candidate)
    require(candidate['item'] == spec['item'] and candidate['file'] == task['fanout']['target_file'], 'candidate media target mismatch')
    details = inspect_image(run, candidate)
    expected_w, expected_h = map(int, spec['size'].split('x'))
    require((details['width'], details['height']) == (expected_w, expected_h), 'image dimensions differ from task size')
    revision = task['fanout']['revision']
    if spec['kind'] == 'board':
        name = spec['item'] + f'_r{revision:03d}'
        identity = {'board_id': spec['item'], 'reference_key': spec['item']}
    else:
        asset = spec['asset']
        name = Path(canonical_filename(asset['id'], asset['display_name'], spec['state_id'], spec['view'], revision)).stem
        identity = {'asset_id': asset['id'], 'state_id': spec['state_id'], 'view': spec['view'], 'reference_key': spec['reference_key']}
    return dict(candidate, **details, **identity, kind=spec['kind'], revision=revision, canonical_name=name,
                consumed_refs=task['fanout']['references'])
