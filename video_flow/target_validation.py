"""Local, source-run-independent checks for universal/Kling handoffs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import unicodedata

from . import delivery_cues
from .contracts import FlowError, require, text
from .delivery_validation import (
    MANIFEST_PATH, REPORT_PATH, _check_timeline, _index, _rows, file_hash, inspect_image, package_path,
)
from .transition_routing import HANDOFF_PATH, HANDOFF_ROLE, PROTOCOL, handoff_text, route_edges
from .voice_handoff import VOICE_DIRECTORY, inspect_audio

TARGET_SCHEMA = 'target_handoff_v1'
_DIRECTION_MARKER = '--- 已批准动作与切换（仅将平台标签改为本地素材编号） ---\n'


def target_status(target):
    return {
        'status': 'local_handoff_ready',
        'platform_binding_status': 'pending',
        'external_result_status': 'unverified',
        'target_constraints': {'status': 'not_applicable' if target == 'universal' else 'unverified',
                               'automatic_retiming': False},
        'target_audio_status': 'unverified',
    }


def body_hash(direction):
    return hashlib.sha256(direction.encode('utf-8')).hexdigest()


def segment_instructions(target, segment):
    label = '可灵 Kling' if target == 'kling' else '通用'
    header = [
        f'【{label}本地片段交接：{segment["video_id"]}】',
        f"源计划时长：{segment['duration_ms']} 毫秒；不是平台支持时长的承诺。",
        '实际平台版本、时长、参考位与原生音频能力待核实；不自动拆段，不把交接当平台提示或绑定回执。',
        '按下列编号核对本目录文件；〔素材N〕和〔声音参考N〕不是可直接提交的平台标签。',
        '本地素材绑定：',
        *[f"素材{r['slot']}｜{r['file']}｜{r['reference_key']}｜{r['role']}" for r in segment['references']],
        '源镜头机位：',
        *[f"{row['shot_id']}｜{row['span_id']}｜{row['shot_size']}｜{row['camera_position']}"
          for row in segment['camera_positions']],
        f"声音与对白：{PurePosixPath(segment['audio_handoff_path']).name}（如无原生绑定则按此做后期）。",
        '仅使用本段获批动作与段内切点；跨段剪接及声音桥见包根目录的《剪辑交接.txt》（如有）。',
        '',
    ]
    return '\n'.join(header) + '\n' + _DIRECTION_MARKER


def audio_handoff(segment):
    plan = segment['audio_plan']
    if plan['source_delivery'] == 'postproduction':
        source = '原方案已要求后期配音，不把后期声画错当生成指令。'
    else:
        source = '原方案支持原生声音；此目标未核实同一配音/声音参考绑定，先保留后期交接。'
    rows = [
        f"本地声音与对白交接：{segment['video_id']}", source,
        '音色样例只作声音参考，不是本段成品音轨；保留说话人、对白、停顿和声音动机。',
        '下方毫秒数为本段局部镜头范围，不代表逐字对齐。跨段声桥见包根目录的《剪辑交接.txt》（如有）。',
    ]
    if segment['voice_references']:
        rows += ['', '角色音色参考：', *[
            f"声音参考{r['slot']}｜{r['file']}｜{r['speaker_id']}｜{r['role']}"
            for r in segment['voice_references']]]
    else:
        rows += ['', '本段没有已提供的角色音色参考，不补造音轨。']
    cues = segment['dialogue_cues']
    if cues:
        by_id = {voice['voice_id']: voice for voice in segment['voice_references']}
        by_span = {row['span_id']: row for row in plan['timeline']}
        rows += ['', '对白与说话人：']
        for cue in cues:
            voice = by_id.get(cue.get('voice_id'))
            span = by_span.get(cue.get('span_id'))
            when = f"{span['local_start_ms']}–{span['local_end_ms']} 毫秒" if span else '原资料未给本段逐镜时码'
            voice_label = f"声音参考{voice['slot']}" if voice else '未提供角色音色'
            rows.append(f"{cue['cue_id']}｜{when}｜说话人：{cue['speaker_id']}｜{voice_label}｜“{cue['text']}”")
    if 'locked_cues' in segment:
        rows += ['', '锁定对白与同期声保留在已批准正文；指定后期的声音只在包根目录《声音后期交接.txt》（如有）。']
        return '\n'.join(rows)
    if plan['direction']:
        rows += ['', '源方案声音总览：', plan['direction']]
    if plan['timeline']:
        rows += ['', '局部声音/动作关联：']
        for row in plan['timeline']:
            rows.append(f"{row['local_start_ms']}–{row['local_end_ms']} 毫秒｜{row['span_id']}｜{row['sound']}")
    return '\n'.join(rows)


def _load_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FlowError(f'unreadable target handoff JSON: {path.name}') from exc


def verify_target_package(path):
    """Verify portable contents, not unsigned manifest authenticity or platform quality."""
    root = Path(path).absolute()
    is_link = lambda p: p.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(p)
    require(root.is_dir() and not is_link(root), 'package root must be a real directory')
    manifest = _load_json(package_path(root, MANIFEST_PATH))
    require(isinstance(manifest, dict) and manifest.get('schema_version') == TARGET_SCHEMA,
            'unsupported target handoff manifest')
    target = manifest.get('target')
    require(target in ('universal', 'kling'), 'unknown target handoff')
    require(type(manifest.get('synthetic')) is bool and all(
        manifest.get(key) == value for key, value in target_status(target).items()
    ) and manifest.get('external_video_result') == 'unverified', 'invalid external target verification claim')
    source_hashes = manifest.get('source_content_hashes')
    require(isinstance(source_hashes, dict) and
            all(text(source_hashes.get(key)) for key in ('storyboard', 'production_plan', 'video_prompts')),
            'missing reviewed source content fingerprints')
    files = _index(_rows(manifest.get('files'), 'files', nonempty=True), 'path', 'files')
    require(not {MANIFEST_PATH, REPORT_PATH} & files.keys(), 'manifest/report must not hash themselves')
    require(len({unicodedata.normalize('NFC', k).casefold() for k in files}) == len(files),
            'portable filename collision')
    actual = set()
    for entry in root.rglob('*'):
        require(not is_link(entry), f'linked package entry: {entry.relative_to(root)}')
        if entry.is_file():
            actual.add(entry.relative_to(root).as_posix())
    require(actual - {MANIFEST_PATH, REPORT_PATH} == files.keys(), 'target package file inventory mismatch')

    images, audio, texts = 0, 0, {}
    image_roles = {'asset_image', 'board_image', 'segment_media'}
    voice_roles = {'voice_reference', 'segment_voice_reference'}
    for relative, row in files.items():
        payload = package_path(root, relative)
        require(type(row.get('size')) is int and row['size'] > 0 and payload.stat().st_size == row['size'],
                f'file size mismatch: {relative}')
        require(file_hash(payload) == row.get('sha256'), f'file hash mismatch: {relative}')
        role = row.get('role')
        if role in image_roles | voice_roles:
            is_image = role in image_roles
            details = inspect_image(payload) if is_image else inspect_audio(payload)
            require(all(row.get(key) == value for key, value in details.items()), f'media metadata mismatch: {relative}')
            images += is_image
            audio += not is_image
        else:
            try:
                body = payload.read_text(encoding='utf-8-sig')
            except UnicodeError as exc:
                raise FlowError(f'unreadable target handoff text: {relative}') from exc
            require(text(body), f'empty target handoff text: {relative}')
            if role in {'kling_prompt', 'universal_prompt', 'segment_audio_handoff'}:
                require('{{ref:' not in body, f'unresolved reference token: {relative}')
            texts[relative] = body

    def file_entry(relative, role):
        require(text(relative) and files.get(relative, {}).get('role') == role, f'missing {role} file: {relative}')
        return files[relative]

    for rel, role in (('00_审片看板.html', 'visual_review_board'), ('交付说明.txt', 'delivery_list'),
                      ('01_剧本与风格/剧本.txt', 'story_text'), ('01_剧本与风格/视觉风格.txt', 'style_text'),
                      ('02_分镜与剪辑/详细分镜.txt', 'storyboard_text'), ('02_分镜与剪辑/分镜数据.json', 'storyboard_json'),
                      ('02_分镜与剪辑/声画剪辑表.txt', 'edit_sound_text'), ('03_视觉资产库/资产清单.json', 'assets_json')):
        file_entry(rel, role)
    storyboard = _load_json(package_path(root, '02_分镜与剪辑/分镜数据.json'))
    require(isinstance(storyboard, dict), 'invalid target storyboard')
    storyboard_hash = hashlib.sha256(json.dumps(storyboard, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    require(storyboard_hash == source_hashes['storyboard'], 'storyboard differs from reviewed source fingerprint')
    shot_authored = _index(_rows(storyboard.get('items'), 'storyboard.items', nonempty=True), 'id', 'storyboard')
    shots = _index(_rows(manifest.get('shots'), 'shots', nonempty=True), 'shot_id', 'shots')
    require(shots.keys() == shot_authored.keys(), 'target shot coverage mismatch')
    for shot_id, row in shots.items():
        require(all(row.get(k) == shot_authored[shot_id].get(k) for k in ('duration_ms', 'scene_id', 'order')),
                f'target shot scope mismatch: {shot_id}')
    primary = {}
    for asset in _rows(manifest.get('assets'), 'assets'):
        for ref in _rows(asset.get('references'), 'asset.references'):
            key = ref.get('reference_key')
            require(text(key) and key not in primary, f'duplicate asset reference: {key}')
            file_entry(ref.get('path'), 'asset_image')
            primary[key] = ref['path']
    for board in _rows(manifest.get('boards'), 'boards', nonempty=True):
        key = board.get('board_id')
        require(text(key) and key not in primary, f'duplicate board reference: {key}')
        file_entry(board.get('path'), 'board_image')
        primary[key] = board['path']
    voices = _index(_rows(manifest.get('voice_references'), 'voices'), 'voice_id', 'voices')
    require(manifest.get('voice_reference_status') in ('provided', 'not_provided'), 'invalid target voice status')
    for row in voices.values():
        rec = file_entry(row.get('path'), 'voice_reference')
        require(PurePosixPath(row['path']).parent.as_posix() == VOICE_DIRECTORY
                and all(row.get(k) == rec.get(k) for k in ('sha256', 'format', 'duration_ms')), 'target voice metadata mismatch')

    segments = _index(_rows(manifest.get('segments'), 'segments', nonempty=True), 'video_id', 'segments')
    if 'segment_layout' in manifest:
        from . import quad
        require(manifest['segment_layout'] == quad.LAYOUT and manifest.get('source_prompt_style') == 'dynamic',
                'unexpected segment layout')
        quad.check_shots(shots.values())
        for sid, shot in shots.items():
            require(all(shot.get(k) == shot_authored[sid].get(k) for k in quad.FIELDS),
                    f'target quad fields differ from storyboard: {sid}')
        pairs = {(e['from_shot_id'], e['to_shot_id']) for e in storyboard.get('transition_edges', [])}
    approved_cues = None
    if delivery_cues.FIELD in manifest or any(p in files for p in (delivery_cues.SOURCE_PATH, delivery_cues.POST_PATH)):
        require(manifest.get(delivery_cues.FIELD) == delivery_cues.PROTOCOL
                and manifest.get('source_prompt_style') == 'dynamic', 'invalid target locked cue protocol')
        file_entry(delivery_cues.SOURCE_PATH, delivery_cues.SOURCE_ROLE)
        cue_source = _load_json(package_path(root, delivery_cues.SOURCE_PATH))
        approved_cues = delivery_cues.locked_cues(cue_source, list(shots.values()), list(segments.values()))
        expected_post = delivery_cues.post_text(approved_cues)
        if expected_post:
            file_entry(delivery_cues.POST_PATH, delivery_cues.POST_ROLE)
            require(texts[delivery_cues.POST_PATH].rstrip() == expected_post.rstrip(), 'target post sound handoff changed')
        else:
            require(delivery_cues.POST_PATH not in files, 'unexpected target post sound handoff')
    if 'source_shot_max_duration_ms' in manifest:
        cap = manifest['source_shot_max_duration_ms']
        require(type(cap) is int and cap == 30000 and all(r['duration_ms'] <= cap for r in shots.values()),
                'invalid reviewed source shot duration limit')
    registered_paths, all_spans, speaks = set(primary.values()) | {row['path'] for row in voices.values()}, {}, False
    for video_id, seg in segments.items():
        _check_timeline(seg, shots, all_spans)
        if 'segment_layout' in manifest:
            quad.check_segment(seg, shots, pairs)
        require(seg.get('duration_ms') == seg.get('generation_duration_ms'), f'target duration mismatch: {video_id}')
        meaning = []
        for span in seg['source_spans']:
            shot_id = span['shot_id']
            meaning.append(dict(shot_id=shot_id, span_id=span['span_id'],
                                shot_size=shot_authored[shot_id]['shot_size'],
                                camera_position=shot_authored[shot_id]['camera_position']))
        require(seg.get('camera_positions') == meaning, f'target camera scope mismatch: {video_id}')
        for role, rows, slot_key in (
            ('segment_media', _index(_rows(seg.get('references'), 'segment references', nonempty=True),
                                     'reference_key', video_id), 'reference_key'),
            ('segment_voice_reference', _index(_rows(seg.get('voice_references'), 'segment voices'),
                                               'voice_id', video_id), 'voice_id'),
        ):
            for idx, (key, ref) in enumerate(rows.items(), 1):
                rec = file_entry(ref.get('path'), role)
                require(PurePosixPath(ref['path']).parent.as_posix() == f'05_视频片段/{video_id}'
                        and ref['path'] not in registered_paths
                        and ref.get('file') == PurePosixPath(ref['path']).name
                        and ref.get('slot') == idx, f'invalid segment file slot: {video_id}/{key}')
                registered_paths.add(ref['path'])
                if slot_key == 'reference_key':
                    expected_path = primary.get(key)
                    require(ref.get('planned_slot') == idx, f'reference slot mismatch: {video_id}/{key}')
                else:
                    require(key in voices and ref.get('speaker_id') == voices[key].get('speaker_id'),
                            f'voice speaker mismatch: {video_id}/{key}')
                    expected_path = voices[key]['path']
                require(expected_path and expected_path == ref.get('source_path')
                        and files[expected_path]['sha256'] == rec['sha256'] == ref.get('sha256'),
                        f'segment source hash mismatch: {video_id}/{key}')
        voice_slots = {r['voice_id']: r['speaker_id'] for r in seg['voice_references']}
        for cue in _rows(seg.get('dialogue_cues'), 'dialogue cues'):
            speaks = True
            require(text(cue.get('cue_id')) and text(cue.get('speaker_id')) and text(cue.get('text'))
                    and isinstance(cue.get('video_ids'), list) and video_id in cue['video_ids']
                    and (not cue.get('voice_id') or voice_slots.get(cue['voice_id']) == cue['speaker_id']),
                    f'dialogue binding mismatch: {video_id}')
        plan = seg.get('audio_plan')
        require(isinstance(plan, dict) and plan.get('source_delivery') in ('native', 'postproduction'),
                f'missing approved audio plan: {video_id}')
        local_scope = [row for row in seg['timeline'] if row.get('span_id')]
        audio_rows = _rows(plan.get('timeline'), 'audio plan timeline')
        require(len(audio_rows) == len(local_scope) and all(
            text(r.get('sound')) and {k: v for k, v in r.items() if k != 'sound'} == base
            for r, base in zip(audio_rows, local_scope)
        ), f'audio timeline differs from source: {video_id}')
        header = segment_instructions(target, seg)
        relative = seg.get('prompt_path')
        file_entry(relative, 'kling_prompt' if target == 'kling' else 'universal_prompt')
        cue_path = seg.get('audio_handoff_path')
        file_entry(cue_path, 'segment_audio_handoff')
        for dest in (relative, cue_path):
            require(PurePosixPath(dest).parent.as_posix() == f'05_视频片段/{video_id}',
                    f'segment instruction in wrong directory: {video_id}')
        direction = texts[relative][len(header):].rstrip()
        require(texts[relative].startswith(header)
                and body_hash(direction) == seg.get('direction_sha256'),
                f'approved direction or references changed: {video_id}')
        if approved_cues is not None:
            locked_for_video = [cue for cue in approved_cues if cue['video_id'] == video_id]
            require(seg.get('locked_cues') == locked_for_video, f'approved target cue inventory mismatch: {video_id}')
            delivery_cues.check_prompt(direction, seg, locked_for_video)
        else:
            require('locked_cues' not in seg, f'locked target cues missing source protocol: {video_id}')
        require(texts[cue_path].rstrip() == audio_handoff(seg).rstrip(), f'audio handoff changed: {video_id}')
    require(bool(voices or speaks) == (manifest['voice_reference_status'] == 'provided'),
            'target voice inventory claims unavailable voices')
    require(registered_paths == {p for p,v in files.items() if v['role'] in image_roles | voice_roles},
            'unused or missing media files in target handoff')
    if 'transition_edges' in storyboard and manifest.get('source_prompt_style') == 'dynamic':
        routes = route_edges(storyboard['transition_edges'], list(segments.values()))
        require(manifest.get('transition_protocol') == PROTOCOL and manifest.get('transition_routes') == routes,
                'target transition routes differ from source storyboard')
        handoff = handoff_text(routes)
        require(manifest.get('transition_handoff_path') == (HANDOFF_PATH if handoff else None),
                'missing target postproduced transition handoff')
        if handoff:
            file_entry(HANDOFF_PATH, HANDOFF_ROLE)
            require(texts[HANDOFF_PATH].rstrip() == handoff.rstrip(), 'target transition handoff differs from source storyboard')
    else:
        require(not any(k in manifest for k in ('transition_protocol', 'transition_routes', 'transition_handoff_path')),
                'target handoff invents transition routes')
    return {'passed': True, 'target': target, 'files_checked': len(files), 'images_decoded': images,
            **({'locked_cues_checked': len(approved_cues),
                'approved_post_sounds_checked': sum(c['delivery'] == 'post' for c in approved_cues)}
               if approved_cues is not None else {}),
            'audio_verified': audio, 'segments_checked': len(segments), 'synthetic': manifest['synthetic'],
            'platform_binding_status': 'pending', 'external_result_status': 'unverified'}
