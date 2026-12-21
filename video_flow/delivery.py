"""Deterministic TXT, image, and voice-reference export of an accepted production snapshot."""
from __future__ import annotations
from . import delivery_cues, quad

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import uuid

from .contracts import FlowError, require, text
from .delivery_validation import (ASSET_DIRECTORIES, MANIFEST_PATH, REPORT_PATH,
                                  file_hash, inspect_image, package_path, verify_package)
from .voice_handoff import (VOICE_DIRECTORY, inspect_audio, render_voice_section)


def _items(artifacts, name):
    value = artifacts.get(name)
    require(isinstance(value, dict) and isinstance(value.get('items'), list), f'missing artifact: {name}')
    return value['items']


def _name(value, location):
    from .registry import safe_name
    require(text(value), f'missing name: {location}')
    # Never silently sanitize: prompt names and files must agree byte for byte.
    require(safe_name(value) == value, f'noncanonical name: {location}')
    return value


def _seconds(milliseconds):
    require(type(milliseconds) is int and milliseconds >= 0, 'duration must be integer milliseconds')
    return f'{milliseconds / 1000:.3f}'.rstrip('0').rstrip('.')


def _without_scene_prompt_references(body, scene_references, tag_template):
    """Keep scene uploads in the V folder while removing them from prompt text."""
    rendered = body
    for reference in scene_references:
        tag = tag_template.format(slot=reference['planned_slot'])
        canonical = re.escape(reference['canonical_name'])
        rendered = re.sub(
            r'(?m)^(?:' + re.escape(tag) + r'：)?' + canonical
            + r'(?:；用途：[^\r\n]*)?\r?\n?',
            '', rendered,
        )
        rendered = rendered.replace(tag + f'（{reference["canonical_name"]}）', '')
        rendered = re.sub(re.escape(tag) + r'(?![0-9])', '', rendered)
    rendered = rendered.replace('；；', '；').replace('。；', '；')
    return rendered


def _story_text(story):
    lines = []
    for row in story:
        lines += [f"场次：{row['id']}", f"地点：{row['location']}", f"时间：{row['time']}",
                  f"时长：{_seconds(row['duration_ms'])}秒", '出场角色：' + '、'.join(row['characters']),
                  f"场次目标：{row['scene_goal']}", f"动作：{row['action']}"]
        for dialogue in row.get('dialogue', []):
            lines.append(f"{dialogue['speaker_id']}：{dialogue['text']}" +
                         (f"（{dialogue['delivery_note']}）" if dialogue.get('delivery_note') else ''))
        if row.get('narration'):
            lines.append('旁白：' + row['narration'])
        lines.append('')
    return '\n'.join(lines)


def _storyboard_text(shots):
    labels = [('scene_id', '场次'), ('shot_size', '景别'), ('camera_position', '机位'),
              ('primary_camera_motion', '主运镜'), ('action', '动作'), ('start_state', '起始状态'),
              ('end_state', '结束状态'), ('axis', '轴线'), ('cut_motivation', '衔接动机'),
              ('lighting', '光线'), ('sound', '声音')]
    lines = []
    for row in shots:
        lines += [f"镜号：{row['id']}", f"时长：{_seconds(row['duration_ms'])}秒"]
        lines += [f'{label}：{row[field]}' for field, label in labels]
        bindings = row.get('asset_bindings', [])
        lines.append('资产引用：' + '；'.join(f"{ref['asset_id']} / {ref['state_id']} / {ref.get('purpose', '')}" for ref in bindings))
        lines.append('')
    return '\n'.join(lines)


def export_production_package(run, artifacts, output, config):
    """Export accepted artifacts; parent must audit acceptance and hold the run lock.

    No source run files are modified. Only a new sibling temporary directory is
    mutated before independent verification and the final no-overwrite rename.
    """
    bundle = config if 'production' in config else None
    config = config['production'] if bundle else config
    run, output = Path(run).resolve(), Path(output).absolute()
    require(not output.exists() and not output.is_symlink(), 'delivery destination already exists')
    require(output.parent.is_dir(), 'delivery destination parent must exist')
    require(not output.resolve().is_relative_to(run / 'artifacts'), 'delivery cannot overwrite artifact storage')
    encoding = config.get('delivery', {}).get('text_encoding', 'utf-8-sig')
    dynamic = config.get('prompt_style') == 'dynamic'
    require(encoding in ('utf-8', 'utf-8-sig'), 'unsupported delivery text encoding')
    story = _items(artifacts, 'story')
    shots = _items(artifacts, 'storyboard')
    assets = _items(artifacts, 'assets')
    shots_by_id = {row['id']: row for row in shots}
    assets_by_id = {row['id']: row for row in assets}
    media = _items(artifacts, 'asset_media')
    board_media = _items(artifacts, 'board_media')
    prompts = _items(artifacts, 'video_prompts')
    plan = artifacts.get('production_plan', {})
    segments, boards = plan.get('segments'), plan.get('boards')
    require(isinstance(segments, list) and segments and isinstance(boards, list) and boards,
            'missing production plan')
    require(story and shots and prompts, 'production content must not be empty')
    prompt_index = {row.get('video_id'): row for row in prompts}
    require(len(prompt_index) == len(prompts) and set(prompt_index) == {s['video_id'] for s in segments},
            'video prompt segment coverage mismatch')
    media_index = {row.get('reference_key', row.get('item')): row for row in media}
    require(len(media_index) == len(media), 'duplicate asset media reference')
    board_index = {row.get('board_id', row.get('item')): row for row in board_media}
    require(len(board_index) == len(board_media) and set(board_index) == {b['board_id'] for b in boards},
            'board media coverage mismatch')
    temporary = output.with_name(output.name + '.tmp-' + uuid.uuid4().hex)
    manifest = {'schema_version': '0.2.0', 'package_id': 'PKG-' + uuid.uuid4().hex,
                'status': 'production_package_ready', 'platform_binding_status': 'pending',
                'external_result_status': 'unverified', 'board_max_panels': config.get('board_max_panels', 4),
                'files': [], 'assets': [], 'asset_categories': {}, 'voice_references': [],
                'voice_reference_status': 'not_provided',
                'prompt_style': 'dynamic' if dynamic else 'legacy',
                'prompt_reference_policy': ({
                    'scene_declaration_in_video_prompt': False,
                    'storyboard_declarations_at_prompt_start': True,
                    'segment_mapping_file': False,
                } if dynamic else {
                    'scene_declaration_in_video_prompt': False,
                }),
                'segments': [], 'boards': [],
                'shots': [{'shot_id': row['id'], 'duration_ms': row['duration_ms'],
                           'order': row['order'], 'scene_id': row['scene_id'],
                           'asset_bindings': row.get('asset_bindings', [])} for row in shots],
                'source_content_hashes': {name: hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
                    for name, value in artifacts.items() if isinstance(value, dict)}}
    cue_source = approved_cues = None
    if delivery_cues.enabled(config):
        require(dynamic, 'locked cues require dynamic Seedance output')
        cue_source = delivery_cues.snapshot(artifacts['story'], artifacts['edit_sound'])
        approved_cues = delivery_cues.locked_cues(cue_source, shots, segments)
        manifest[delivery_cues.FIELD] = delivery_cues.PROTOCOL
    if 'source_shot_max_duration_ms' in config:
        manifest['source_shot_max_duration_ms'] = config['source_shot_max_duration_ms']
    if 'segment_layout' in config:
        require(config['segment_layout'] == quad.LAYOUT and dynamic, 'invalid quad configuration')
        manifest['segment_layout'] = quad.LAYOUT
        for target, shot in zip(manifest['shots'], shots):
            target.update({k: shot[k] for k in quad.FIELDS if k in shot})
    transition_table = None
    if dynamic and 'transition_edges' in artifacts['storyboard']:
        from .transition_contract import validate_storyboard
        from .transition_routing import HANDOFF_PATH, PROTOCOL, handoff_text, route_edges
        validate_storyboard(artifacts['storyboard'], artifacts['story'])
        routes = route_edges(artifacts['storyboard']['transition_edges'], segments)
        require(plan.get('transition_routes') == routes, 'delivery transition routing differs from storyboard')
        manifest['transition_protocol'] = PROTOCOL
        manifest['transition_routes'] = routes
        transition_table = handoff_text(routes)
        if transition_table:
            manifest['transition_handoff_path'] = HANDOFF_PATH
    if dynamic and config.get('frame_contract') == 'scoped_v1':
        manifest['frame_contract'] = 'scoped_v1'
    manifest['synthetic'] = config.get('media_mode') == 'mock'
    if bundle:
        platform, provider = bundle['platform'], bundle['provider']
        selected_mode = config['selected_mode']
        require(selected_mode in platform['modes'], 'unknown selected platform mode')
        manifest['platform_profile'] = {'profile_id': platform['profile_id'], 'status': platform['status'],
            'selected_mode': selected_mode, 'limits': platform['modes'][selected_mode]}
        manifest['synthetic'] = manifest['synthetic'] or platform['status'] == 'test_only' or provider.get('test_only', False)
    if manifest['synthetic']:
        manifest['status'] = 'synthetic_package_ready'
    files = {}
    by_source = {}
    source_rows = {}
    reference_paths = {}
    asset_kind_by_key = {}

    def add_text(relative, body, role):
        require(text(body), f'empty generated text: {relative}')
        target = package_path(temporary, relative, exists=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body.rstrip() + '\n', encoding=encoding)
        record = {'path': relative, 'role': role, 'size': target.stat().st_size, 'sha256': file_hash(target)}
        require(relative not in files, f'duplicate delivery file: {relative}')
        files[relative] = record

    def add_image(row, relative, *, role=None, track_primary=True):
        source = package_path(run, row['file'])
        require(file_hash(source) == row.get('sha256'), f'media hash mismatch: {row["file"]}')
        details = inspect_image(source)
        require(all(row.get(key, actual) == actual for key, actual in details.items()),
                f'media metadata mismatch: {row["file"]}')
        require(relative not in files, f'duplicate delivery image: {relative}')
        target = package_path(temporary, relative, exists=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        require(file_hash(target) == row['sha256'], f'copy hash mismatch: {relative}')
        if role is None:
            role = ('asset_image' if PurePosixPath(relative).parts[0] in ASSET_DIRECTORIES.values()
                    else 'board_image')
        files[relative] = {'path': relative, 'role': role, 'size': target.stat().st_size,
                           'sha256': row['sha256'], **details}
        if track_primary:
            by_source[(row['file'], row['sha256'])] = relative
        source_rows[(row['file'], row['sha256'])] = row

    def add_audio(row, relative, *, role):
        source = package_path(run, row['file'])
        require(file_hash(source) == row.get('sha256'), f'voice hash mismatch: {row["file"]}')
        details = inspect_audio(source)
        require(row.get('format') == details['format']
                and row.get('duration_ms') == details['duration_ms'],
                f'voice metadata mismatch: {row["file"]}')
        require(relative not in files, f'duplicate voice file: {relative}')
        target = package_path(temporary, relative, exists=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        require(file_hash(target) == row['sha256'], f'voice copy hash mismatch: {relative}')
        files[relative] = {'path': relative, 'role': role, 'size': target.stat().st_size,
                           'sha256': row['sha256'], **details}

    temporary.mkdir()
    try:
        for directory in (*ASSET_DIRECTORIES.values(), VOICE_DIRECTORY, '分镜板', '_校验'):
            (temporary / directory).mkdir()
        if approved_cues is not None:
            add_text(delivery_cues.SOURCE_PATH, json.dumps(cue_source, ensure_ascii=False, indent=2),
                     delivery_cues.SOURCE_ROLE)
            post_sound = delivery_cues.post_text(approved_cues)
            if post_sound:
                add_text(delivery_cues.POST_PATH, post_sound, delivery_cues.POST_ROLE)
        story_text = _story_text(story)
        if dynamic and artifacts['story'].get('transition_intents'):
            story_text += '\n镜头接点意图（仅关键节拍）\n'
            for intent in artifacts['story']['transition_intents']:
                story_text += (f"{intent['id']}｜{intent['from_scene_id']} → {intent['to_scene_id']}：{intent['purpose']}\n"
                               f"承接线索：{intent['bridge']}；揭示时机：{intent['reveal']}\n")
        add_text('剧本.txt', story_text, 'story')
        board_text = _storyboard_text(shots)
        if 'transition_protocol' in manifest:
            from .transition_routing import METHOD_NAMES
            board_text += '\n接点复审索引（不上传为模型提示词）\n'
            for route in manifest['transition_routes']:
                edge = route['edge']
                destination = '段内生成' if route['execution'] == 'generation' else '跨段剪辑'
                board_text += (f"{edge['from_shot_id']} → {edge['to_shot_id']}｜"
                               f"{METHOD_NAMES[edge['method']]}｜{destination}\n"
                               f"出：{edge['exit_cue']}；入：{edge['entry_cue']}；点：{edge['cut_cue']}\n")
            if not manifest['transition_routes']:
                board_text += '本项目没有相邻源镜接点。\n'
        add_text('详细分镜.txt', board_text, 'storyboard')
        handoff = artifacts.get('voice_handoff', {'voices': [], 'cues': []})
        require(isinstance(handoff, dict) and isinstance(handoff.get('voices'), list)
                and isinstance(handoff.get('cues'), list), 'invalid voice handoff')
        if handoff.get('voices') or handoff.get('cues'):
            manifest['voice_reference_status'] = 'provided'
        voices = handoff['voices']
        dialogue_cues = handoff['cues']
        voice_index = {}
        speaker_index = {}
        voice_paths = {}
        for voice in voices:
            voice_id = voice.get('voice_id')
            speaker_id = voice.get('speaker_id')
            require(text(voice_id) and voice_id not in voice_index, f'duplicate voice id: {voice_id}')
            require(text(speaker_id) and speaker_id not in speaker_index,
                    f'duplicate voice speaker: {speaker_id}')
            stem = _name(voice.get('canonical_name'), voice_id)
            require(PurePosixPath(voice.get('file', '')).suffix.lower() == '.mp3',
                    f'voice must be MP3: {voice_id}')
            relative = f'{VOICE_DIRECTORY}/{stem}.mp3'
            add_audio(voice, relative, role='voice_reference')
            voice_index[voice_id] = voice
            speaker_index[speaker_id] = voice
            voice_paths[voice_id] = relative
            manifest['voice_references'].append({
                'voice_id': voice_id, 'speaker_id': speaker_id,
                'character_id': voice.get('character_id'),
                'canonical_name': stem, 'source_name': voice.get('source_name'),
                'path': relative, 'sha256': voice['sha256'],
                'duration_ms': voice['duration_ms'], 'format': voice['format'],
                'role': voice.get('role', '角色声音参考'),
            })
        cue_index = {}
        for cue in dialogue_cues:
            cue_id = cue.get('cue_id')
            require(text(cue_id) and cue_id not in cue_index, f'duplicate dialogue cue: {cue_id}')
            require(text(cue.get('speaker_id')) and text(cue.get('text')),
                    f'invalid dialogue cue: {cue_id}')
            require(isinstance(cue.get('video_ids'), list) and cue['video_ids']
                    and all(text(value) for value in cue['video_ids']),
                    f'invalid dialogue cue segments: {cue_id}')
            if cue.get('voice_id'):
                require(cue['voice_id'] in voice_index
                        and speaker_index.get(cue['speaker_id'], {}).get('voice_id') == cue['voice_id'],
                        f'unknown or mismatched dialogue voice: {cue_id}')
            if manifest.get('frame_contract') == 'scoped_v1':
                require(len(cue['video_ids']) == 1 and cue['video_ids'][0] in prompt_index,
                        f'dialogue cue must name one real segment: {cue_id}')
            cue_index[cue_id] = cue
        # First copy independently required media. Scene-covered requirements are
        # resolved in a second pass so registry order cannot change the outcome.
        for asset in assets:
            asset_id = asset['id']
            kind = asset['kind']
            require(kind in ASSET_DIRECTORIES, f'unknown asset kind: {asset_id}')
            asset_record = {'asset_id': asset_id, 'kind': kind,
                            'media_requirements': asset['media_requirements'], 'references': []}
            manifest['assets'].append(asset_record)
            for requirement in asset['media_requirements']:
                key = requirement['reference_key']
                row = media_index.get(key)
                if not requirement['required'] and row is None:
                    continue
                if requirement['coverage_policy'] == 'scene_reference' and row is None:
                    continue
                require(row is not None, f'missing required asset image: {key}')
                require(row.get('asset_id') == asset_id and row.get('state_id') == requirement['state_id']
                        and row.get('view') == requirement['view'], f'asset media binding mismatch: {key}')
                stem = _name(row.get('canonical_name'), key)
                suffix = Path(row['file']).suffix.lower()
                relative = ASSET_DIRECTORIES[kind] + '/' + stem + suffix
                add_image(row, relative)
                reference_paths[key] = relative
                asset_kind_by_key[key] = kind
                asset_record['references'].append({'reference_key': key, 'canonical_name': stem,
                    'path': relative, 'media_revision': row['revision'],
                    'asset_kind': kind,
                    'coverage_policy': requirement['coverage_policy'], 'required': requirement['required']})
        used_media = set(reference_paths)
        require(set(media_index) == used_media, 'asset media contains unregistered or duplicate image requirements')
        for asset, asset_record in zip(assets, manifest['assets']):
            for requirement in asset['media_requirements']:
                key = requirement['reference_key']
                if key in reference_paths or not requirement['required']:
                    continue
                covered_by = requirement.get('covered_by_reference_key')
                require(requirement['coverage_policy'] == 'scene_reference' and covered_by in reference_paths,
                        f'missing required asset coverage: {key}')
                relative = reference_paths[covered_by]
                require(relative.startswith('场景资产/'), f'asset must be covered by scene image: {key}')
                reference_paths[key] = relative
                asset_kind_by_key[key] = kind
                asset_record['references'].append({'reference_key': key, 'canonical_name': PurePosixPath(relative).stem,
                    'path': relative, 'asset_kind': kind,
                    'coverage_policy': 'scene_reference', 'covered_by': covered_by, 'required': True})
        for kind in ASSET_DIRECTORIES:
            count = sum(asset['kind'] == kind for asset in assets)
            manifest['asset_categories'][kind] = {'count': count, 'status': 'applicable' if count else 'not_applicable'}
        board_slots = {}
        for board in boards:
            board_id, video_id = board['board_id'], board['video_id']
            _name(board_id, 'board_id')
            _name(video_id, 'video_id')
            row = board_index[board_id]
            stem = _name(row.get('canonical_name'), board_id)
            board_slots[video_id] = board_slots.get(video_id, 0) + 1
            upload_stem = (f"{board_slots[video_id]:02d}_{stem}" if dynamic else stem)
            relative = f"分镜板/{video_id}/{upload_stem}{Path(row['file']).suffix.lower()}"
            add_image(row, relative)
            require(board_id not in reference_paths, f'board/reference id collision: {board_id}')
            reference_paths[board_id] = relative
            manifest['boards'].append({**board, 'path': relative})
        for segment in segments:
            video_id = segment['video_id']
            prompt = prompt_index[video_id]
            require(prompt.get('duration_ms') == segment['generation_duration_ms']
                    and prompt.get('mode') == segment['mode'],
                    f'prompt/plan mismatch: {video_id}')
            require(isinstance(prompt.get('timeline'), list) and len(prompt['timeline']) == len(segment['timeline']),
                    f'prompt/plan timeline coverage mismatch: {video_id}')
            for actual, planned in zip(prompt['timeline'], segment['timeline']):
                require(all(actual.get(key) == planned.get(key) for key in ('local_start_ms', 'local_end_ms', 'span_id', 'padding_id')),
                        f'prompt/plan timeline mismatch: {video_id}')
            refs = []
            for reference in prompt['references']:
                key = reference['reference_key']
                relative = by_source.get((reference['file'], reference['sha256']))
                require(relative is not None and reference_paths.get(key) == relative, f'unresolved reference: {video_id}/{key}')
                expected_stem = (f"{reference['planned_slot']:02d}_{reference['canonical_name']}"
                                 if dynamic and key in board_index else reference['canonical_name'])
                require(PurePosixPath(relative).stem == expected_stem, f'reference name mismatch: {video_id}/{key}')
                source_row = source_rows[(reference['file'], reference['sha256'])]
                require(reference.get('media_revision', source_row['revision']) == source_row['revision'],
                        f'reference revision mismatch: {video_id}/{key}')
                refs.append({k: reference[k] for k in ('reference_key', 'canonical_name', 'sha256', 'planned_slot', 'role')})
                for field in ('display_name', 'asset_id', 'asset_kind'):
                    if field in reference:
                        refs[-1][field] = reference[field]
                refs[-1]['source_path'] = relative
                if key in board_index:
                    local_path = relative
                else:
                    suffix = Path(relative).suffix.lower()
                    upload_stem = (f"{reference['planned_slot']:02d}_{reference['canonical_name']}"
                                   if dynamic else reference['canonical_name'])
                    local_path = f"分镜板/{video_id}/{upload_stem}{suffix}"
                    add_image(source_row, local_path, role='segment_reference_image', track_primary=False)
                refs[-1]['path'] = local_path
            declarations = prompt.get('storyboard_declarations', [])
            if dynamic:
                require(isinstance(declarations, list) and declarations,
                        f'missing storyboard declarations: {video_id}')
                declared_shots = [row.get('shot_id') for row in declarations]
                expected_shots = [span['shot_id'] for span in segment['source_spans']]
                require(declared_shots == expected_shots,
                        f'storyboard declaration coverage/order mismatch: {video_id}')
                require([row.get('planned_slot') for row in declarations] == list(range(1, len(declarations) + 1)),
                        f'storyboard declarations must lead upload order: {video_id}')
                for declaration in declarations:
                    key = declaration.get('reference_key')
                    ref = next((row for row in refs if row['reference_key'] == key), None)
                    require(ref is not None and key in board_index,
                            f'invalid storyboard declaration reference: {video_id}/{key}')
                    require(declaration.get('planned_slot') == ref['planned_slot']
                            and declaration.get('canonical_name') == ref['canonical_name'],
                            f'storyboard declaration metadata mismatch: {video_id}/{key}')
            active_cues = [
                cue for cue in dialogue_cues if video_id in cue['video_ids']
            ]
            dynamic_character_ids = {
                binding.get('asset_id')
                for span in segment['source_spans']
                for binding in shots_by_id[span['shot_id']].get('asset_bindings', [])
                if assets_by_id.get(binding.get('asset_id'), {}).get('kind') == 'character'
            }
            character_ids = sorted(set(
                dynamic_character_ids if dynamic else {
                    reference['reference_key'].split('.', 1)[0]
                    for reference in refs
                    if reference['reference_key'].startswith('CHAR')
                }
            ))
            require(all(text(value) for value in character_ids),
                    f'invalid segment character inventory: {video_id}')
            scene_references = [
                reference for reference in refs
                if asset_kind_by_key.get(reference['reference_key']) == 'space'
            ]
            active_voice_ids = [
                voice['voice_id'] for voice in voices
                if voice.get('character_id') in character_ids
            ]
            active_voice_ids.extend(
                cue['voice_id'] for cue in active_cues if cue.get('voice_id')
            )
            active_voice_ids = list(dict.fromkeys(active_voice_ids))
            segment_voice_refs = []
            for voice_slot, voice_id in enumerate(active_voice_ids, 1):
                voice = voice_index[voice_id]
                relative = voice_paths[voice_id]
                name = PurePosixPath(relative).name
                local_name = f'{voice_slot:02d}_{name}' if dynamic else name
                local_path = f'分镜板/{video_id}/{local_name}'
                add_audio(voice, local_path, role='segment_voice_reference')
                segment_voice_refs.append({
                    'voice_id': voice_id, 'speaker_id': voice['speaker_id'],
                    'character_id': voice.get('character_id'),
                    'canonical_name': voice['canonical_name'],
                    'source_path': relative, 'path': local_path,
                    'sha256': voice['sha256'], 'duration_ms': voice['duration_ms'],
                    'format': voice['format'], 'role': voice.get('role', '角色声音参考'),
                })
            prompt_path = f'分镜板/{video_id}/{video_id}_视频提示词.txt'
            mapping_path = f'分镜板/{video_id}/{video_id}_参考图映射.txt'
            prompt_text = prompt['prompt']
            image_tag = (manifest.get('platform_profile') or {}).get('limits', {}).get(
                'image_tag_template', '@图片{slot}'
            )
            prompt_text = _without_scene_prompt_references(
                prompt_text, scene_references, image_tag
            )
            if handoff.get('voices') or handoff.get('cues'):
                if dynamic:
                    from .voice_handoff import render_dynamic_voices
                    prompt_text = render_dynamic_voices(prompt_text, segment_voice_refs, active_cues,
                        scoped_segment=segment if manifest.get('frame_contract') == 'scoped_v1' else None)
                else:
                    prompt_text = render_voice_section(
                        video_id, prompt_text, voices, dialogue_cues,
                        character_ids=character_ids,
                    )
            locked_for_video = None if approved_cues is None else [c for c in approved_cues if c['video_id'] == video_id]
            if locked_for_video is not None:
                delivery_cues.check_prompt(prompt_text, segment, locked_for_video)
            add_text(prompt_path, prompt_text, 'video_prompt')
            if dynamic:
                manifest['segments'].append({**segment, 'prompt_path': prompt_path,
                                             **({'locked_cues': locked_for_video} if locked_for_video is not None else {}),
                                             'references': refs,
                                             'storyboard_declarations': declarations,
                                             'voice_references': segment_voice_refs,
                                             'dialogue_cues': active_cues,
                                             'character_ids': character_ids,
                                             'scene_reference_keys': [
                                                 reference['reference_key'] for reference in scene_references
                                             ]})
                continue
            mapping = [f'生成片段：{video_id}', f"模式：{segment['mode']}",
                       f"目标时长：{_seconds(segment['generation_duration_ms'])}秒",
                       '绑定状态：计划上传顺序；实际上传后核对平台显示标签。', '']
            for reference in refs:
                purpose = reference['role']
                if reference in scene_references:
                    purpose += '；场景参考图保留在V目录，不写入视频提示词'
                mapping += [f"计划上传位{reference['planned_slot']}：{reference['path']}",
                            f"正式名称：{reference['canonical_name']}", f"用途：{purpose}", '']
            for index, voice in enumerate(segment_voice_refs, 1):
                mapping += [f"声音参考{index}：{voice['path']}",
                            f"绑定角色：{voice['speaker_id']}",
                            f"正式名称：{voice['canonical_name']}.mp3",
                            f"用途：{voice['role']}", '']
            if active_cues:
                mapping += ['对白与说话人：']
                for cue in active_cues:
                    mapping.append(
                        f"{cue['cue_id']}｜说话人：{cue['speaker_id']}｜“{cue['text']}”"
                    )
                mapping.append('')
            mapping += ['源镜头及保留范围：']
            for span in segment['source_spans']:
                mapping.append(f"{span['shot_id']}：{_seconds(span['source_start_ms'])}—{_seconds(span['source_end_ms'])}秒")
            if segment.get('padding'):
                mapping += ['存在生成补时，补时不计入源剧本时长；按时间映射保留所需区间。']
            if prompt.get('audio_delivery') == 'postproduction':
                from .prompts import reference_text
                tag = (manifest.get('platform_profile') or {}).get('limits', {}).get('image_tag_template', '@图片{slot}')
                mapping += ['', '后期声音交接（本模式不生成原生声音）：', reference_text(prompt['audio'], prompt['references'], tag)]
                for cue in prompt['timeline']:
                    mapping.append(f"{_seconds(cue['local_start_ms'])}—{_seconds(cue['local_end_ms'])}秒：" + reference_text(cue['sound'], prompt['references'], tag))
            add_text(mapping_path, '\n'.join(mapping), 'reference_mapping')
            manifest['segments'].append({**segment, 'prompt_path': prompt_path,
                                         'mapping_path': mapping_path, 'references': refs,
                                         'voice_references': segment_voice_refs,
                                         'dialogue_cues': active_cues,
                                         'character_ids': character_ids,
                                         'scene_reference_keys': [
                                             reference['reference_key'] for reference in scene_references
                                         ]})
        if transition_table:
            from .transition_routing import HANDOFF_ROLE
            add_text(HANDOFF_PATH, transition_table, HANDOFF_ROLE)
        listing = [f"制作包：{manifest['package_id']}",
                   ('状态：合成测试制作包；不能作为实际视觉效果验收。' if manifest['synthetic'] else
                    '状态：前期制作包就绪；外部视频效果尚未验证。'),
                   '平台素材绑定：待执行，请按视频提示词开头的声明顺序上传并核对。',
                   f'剧本场数：{len(story)}；镜头数：{len(shots)}；生成片段数：{len(segments)}；'
                   f'分镜板数：{len(boards)}；角色声音参考数：{len(voices)}。',
                   '分镜板目录规则：每个V目录扁平自包含板图、视频提示词、'
                   '本段实际引用图片及全部同屏角色声音参考；段目录内不设分类子目录。',
                   ('提示词场景政策：场景图保留在V目录；动态模式的素材绑定只在内部清单中保存。'
                    if dynamic else '提示词场景政策：场景图保留在V目录和映射中，但不写场景参考声明或场景图片位。')]
        for kind, directory in ASSET_DIRECTORIES.items():
            category = manifest['asset_categories'][kind]
            listing.append(f"{directory}：{category['count']}项" + ('；不适用。' if not category['count'] else '。'))
        if transition_table:
            listing.append('跨生成段剪接与声桥请看剪辑交接.txt，不重复粘贴到视频提示词。')
        if 'segment_layout' in manifest:
            add_text(quad.PATH, quad.overview(manifest), quad.ROLE)
            listing.append(f'按 {quad.PATH} 查看每次提交的镜头顺序。分格只用于审阅。')
        listing += ['', '文件清单：', *sorted(files), '交付清单.txt', '_校验/manifest.json', '_校验/validation_report.json']
        add_text('交付清单.txt', '\n'.join(listing), 'delivery_list')
        manifest['files'] = [files[key] for key in sorted(files)]
        (temporary / MANIFEST_PATH).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        report = verify_package(temporary)
        (temporary / REPORT_PATH).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        # rename does not replace an existing directory on Windows; the explicit
        # second check also gives a useful message if a competing export won.
        require(not output.exists(), 'delivery destination created during export')
        temporary.rename(output)
        return {'package': str(output), 'manifest': manifest, 'validation': report}
    except BaseException:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise
