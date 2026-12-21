"""Verify a portable production directory from its files, without the source run."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import unicodedata

from .contracts import FlowError, require, text
from . import delivery_cues, quad
from .voice_handoff import VOICE_DIRECTORY, inspect_audio, speech_fragments

ASSET_DIRECTORIES = {'character': '人物资产', 'space': '场景资产', 'prop': '物品资产'}
MANIFEST_PATH = '_校验/manifest.json'
REPORT_PATH = '_校验/validation_report.json'


def package_path(root, relative, *, exists=True):
    """Reject portable-path ambiguities as well as escapes and linked ancestors."""
    from .registry import safe_name
    require(text(relative) and '\\' not in relative, f'invalid package path: {relative!r}')
    value = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    require(not value.is_absolute() and not windows.drive and not windows.root,
            f'absolute package path: {relative}')
    require(all(part not in ('', '.', '..') and ':' not in part for part in relative.split('/')),
            f'unsafe package path: {relative}')
    target = root
    for part in value.parts:
        require(safe_name(part) == part, f'noncanonical package path: {relative}')
        target = target / part
        require(not target.is_symlink() and not getattr(os.path, 'isjunction', lambda _: False)(target),
                f'linked package path: {relative}')
    resolved = target.resolve()
    require(resolved.is_relative_to(root.resolve()) and resolved != root.resolve(),
            f'package path escapes root: {relative}')
    if exists:
        require(target.is_file(), f'missing package file: {relative}')
    return target


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def inspect_image(path):
    """Actual decoding is mandatory; a filename or PNG header is insufficient."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise FlowError('Pillow is required to verify delivery images') from exc
    try:
        with Image.open(path) as source:
            actual_format = source.format
            source.verify()
        with Image.open(path) as source:
            source.load()
            width, height = source.size
        expected = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}
        require(expected.get(Path(path).suffix.lower()) == actual_format,
                f'image extension/format mismatch: {Path(path).name}')
        require(width > 0 and height > 0, f'invalid image dimensions: {Path(path).name}')
        return {'width': width, 'height': height, 'format': actual_format.lower()}
    except FlowError:
        raise
    except (OSError, ValueError, SyntaxError) as exc:
        raise FlowError(f'cannot decode delivery image: {Path(path).name}') from exc


def _integer(value, location, *, positive=False):
    require(type(value) is int and value >= (1 if positive else 0), f'invalid integer: {location}')
    return value


def _rows(value, location, *, nonempty=False):
    require(isinstance(value, list) and (value or not nonempty), f'invalid list: {location}')
    require(all(isinstance(row, dict) for row in value), f'invalid row: {location}')
    return value


def _index(rows, field, location):
    require(all(text(row.get(field)) for row in rows), f'missing {field}: {location}')
    result = {row[field]: row for row in rows}
    require(len(result) == len(rows), f'duplicate {field}: {location}')
    return result


def _check_timeline(segment, shots, all_spans):
    video_id = segment['video_id']
    duration = _integer(segment.get('generation_duration_ms'), video_id + '.duration', positive=True)
    spans = _index(_rows(segment.get('source_spans'), video_id + '.source_spans', nonempty=True),
                   'span_id', video_id)
    for span_id, span in spans.items():
        require(span_id not in all_spans, f'duplicate span_id: {span_id}')
        require(span.get('shot_id') in shots, f'unknown source shot: {span_id}')
        start = _integer(span.get('source_start_ms'), span_id + '.start')
        end = _integer(span.get('source_end_ms'), span_id + '.end', positive=True)
        require(start < end <= shots[span['shot_id']]['duration_ms'], f'invalid source range: {span_id}')
        all_spans[span_id] = dict(span, video_id=video_id)
    padding = _index(_rows(segment.get('padding', []), video_id + '.padding'), 'padding_id', video_id)
    require(not set(spans) & set(padding), f'span/padding id collision: {video_id}')
    cursor, referenced = 0, []
    for row in _rows(segment.get('timeline'), video_id + '.timeline', nonempty=True):
        start = _integer(row.get('local_start_ms'), video_id + '.local_start')
        end = _integer(row.get('local_end_ms'), video_id + '.local_end', positive=True)
        require(start == cursor and end > start, f'timeline gap/overlap: {video_id}@{start}')
        require(('span_id' in row) != ('padding_id' in row), f'ambiguous timeline entry: {video_id}')
        if 'span_id' in row:
            span = spans.get(row['span_id'])
            require(span is not None, f'unknown timeline span: {video_id}')
            require(end - start == span['source_end_ms'] - span['source_start_ms'],
                    f'implicit retiming: {row["span_id"]}')
            referenced.append(row['span_id'])
        else:
            pad = padding.get(row['padding_id'])
            require(pad is not None, f'unknown padding: {video_id}')
            require(end - start == pad.get('duration_ms'), f'padding duration mismatch: {video_id}')
            referenced.append(row['padding_id'])
        cursor = end
    require(cursor == duration, f'timeline duration mismatch: {video_id}')
    require(Counter(referenced) == Counter(list(spans) + list(padding)), f'timeline coverage mismatch: {video_id}')


def verify_package(path):
    """Return a fresh successful report or raise FlowError at the first failed check.

    This establishes internal completeness, not authenticity of an unsigned manifest
    or creative quality. The source run's acceptance audit is a separate requirement.
    """
    root = Path(path).absolute()
    require(root.is_dir() and not root.is_symlink()
            and not getattr(os.path, 'isjunction', lambda _: False)(root),
            'package root must be a real directory')
    for directory in (*ASSET_DIRECTORIES.values(), VOICE_DIRECTORY, '分镜板', '_校验'):
        target = root / directory
        require(target.is_dir() and not target.is_symlink(), f'missing package directory: {directory}')
    for entry in root.rglob('*'):
        require(not entry.is_symlink() and not getattr(os.path, 'isjunction', lambda _: False)(entry),
                f'linked package entry: {entry.relative_to(root)}')
    try:
        manifest = json.loads(package_path(root, MANIFEST_PATH).read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FlowError('unreadable package manifest') from exc
    require(isinstance(manifest, dict) and manifest.get('schema_version') == '0.2.0', 'unsupported delivery manifest')
    require(manifest.get('platform_binding_status') == 'pending', 'invalid platform binding status')
    require(manifest.get('external_result_status') == 'unverified', 'invalid external result status')
    require(type(manifest.get('synthetic')) is bool, 'missing synthetic declaration')
    dynamic = manifest.get('prompt_style') == 'dynamic'
    expected_reference_policy = ({
        'scene_declaration_in_video_prompt': False,
        'storyboard_declarations_at_prompt_start': True,
        'segment_mapping_file': False,
    } if dynamic else {
        'scene_declaration_in_video_prompt': False
    })
    require(manifest.get('prompt_reference_policy') == expected_reference_policy,
            'invalid prompt reference policy')
    require(manifest.get('status') == ('synthetic_package_ready' if manifest['synthetic'] else 'production_package_ready'),
            'package readiness status mismatch')
    profile = manifest.get('platform_profile')
    limits = None
    if profile is not None:
        require(isinstance(profile, dict) and text(profile.get('selected_mode')), 'invalid platform snapshot')
        require(profile.get('status') in ('verified', 'user_supplied', 'test_only', 'unverified'), 'invalid platform verification status')
        require(profile['status'] != 'test_only' or manifest['synthetic'], 'test-only profile cannot claim production readiness')
        limits = profile.get('limits')
        require(isinstance(limits, dict), 'missing platform capacities')
        low = _integer(limits.get('min_duration_ms'), 'platform.min_duration_ms', positive=True)
        high = _integer(limits.get('max_duration_ms'), 'platform.max_duration_ms', positive=True)
        _integer(limits.get('max_images'), 'platform.max_images', positive=True)
        require(low <= high and type(limits.get('supports_multi_shot')) is bool
                and type(limits.get('supports_audio')) is bool, 'invalid platform capacities')
    files = _index(_rows(manifest.get('files'), 'files', nonempty=True), 'path', 'files')
    normalized = [unicodedata.normalize('NFC', name).casefold() for name in files]
    require(len(set(normalized)) == len(normalized), 'portable filename collision')
    require(not {MANIFEST_PATH, REPORT_PATH} & set(files), 'manifest/report must not hash themselves')
    actual = {entry.relative_to(root).as_posix() for entry in root.rglob('*') if entry.is_file()}
    require(actual - {MANIFEST_PATH, REPORT_PATH} == set(files), 'package file inventory mismatch')
    image_count = 0
    audio_count = 0
    texts = {}
    for relative, row in files.items():
        target = package_path(root, relative)
        require(type(row.get('size')) is int and row['size'] > 0 and target.stat().st_size == row['size'],
                f'file size mismatch: {relative}')
        require(text(row.get('sha256')) and row['sha256'] == file_hash(target), f'file hash mismatch: {relative}')
        if row.get('role') in ('asset_image', 'board_image', 'segment_reference_image'):
            details = inspect_image(target)
            image_count += 1
            for key in ('width', 'height', 'format'):
                require(row.get(key) == details[key], f'image metadata mismatch: {relative}.{key}')
        elif row.get('role') in ('voice_reference', 'segment_voice_reference'):
            require(target.suffix.lower() == '.mp3' and row.get('format') == 'mp3',
                    f'invalid voice payload: {relative}')
            audio_count += 1
        elif target.suffix == '.txt' or (relative == quad.PATH and row.get('role') == quad.ROLE):
            try:
                body = target.read_text(encoding='utf-8-sig')
            except UnicodeError as exc:
                raise FlowError(f'invalid UTF-8 text: {relative}') from exc
            require(text(body), f'empty text: {relative}')
            require('{{ref:' not in body, f'unresolved reference token: {relative}')
            texts[relative] = body
        elif relative == delivery_cues.SOURCE_PATH and row.get('role') == delivery_cues.SOURCE_ROLE:
            pass  # Parsed and validated after the shot and segment index is available.
        else:
            raise FlowError(f'unexpected payload format: {relative}')
    for relative, role in (('剧本.txt', 'story'), ('详细分镜.txt', 'storyboard'), ('交付清单.txt', 'delivery_list')):
        require(relative in files and files[relative].get('role') == role, f'missing required text: {relative}')

    voices = _rows(manifest.get('voice_references'), 'voice_references')
    require(manifest.get('voice_reference_status') in ('provided', 'not_provided'),
            'invalid voice reference status')
    if manifest['voice_reference_status'] == 'not_provided':
        require(not voices, 'voice files must be declared when voice references are provided')
    voice_index = _index(voices, 'voice_id', 'voice_references')
    require(len({voice['speaker_id'] for voice in voices}) == len(voices),
            'duplicate voice speaker')
    for voice_id, voice in voice_index.items():
        relative = voice.get('path')
        require(relative in files and files[relative].get('role') == 'voice_reference',
                f'missing voice reference: {voice_id}')
        require(PurePosixPath(relative).parent.as_posix() == VOICE_DIRECTORY,
                f'voice reference must be in {VOICE_DIRECTORY}: {voice_id}')
        require(PurePosixPath(relative).stem == voice.get('canonical_name')
                and PurePosixPath(relative).suffix.lower() == '.mp3',
                f'voice canonical name mismatch: {voice_id}')
        require(files[relative]['sha256'] == voice.get('sha256'),
                f'voice hash mismatch: {voice_id}')
        _integer(voice.get('duration_ms'), voice_id + '.duration_ms', positive=True)
        details = inspect_audio(package_path(root, relative))
        require(details['format'] == voice.get('format')
                and details['duration_ms'] == voice.get('duration_ms'),
                f'voice metadata mismatch: {voice_id}')

    assets = _rows(manifest.get('assets'), 'assets')
    assets_by_id = _index(assets, 'asset_id', 'assets')
    asset_refs = {}
    for asset in assets:
        require(asset.get('kind') in ASSET_DIRECTORIES, f'unknown asset category: {asset.get("asset_id")}')
        requirements = _index(_rows(asset.get('media_requirements'), 'asset.media_requirements'),
                              'reference_key', 'asset.media_requirements')
        declared = _index(_rows(asset.get('references'), 'asset.references'), 'reference_key', 'asset.references')
        require(set(declared) <= set(requirements), f'unregistered asset image: {asset["asset_id"]}')
        require({key for key, row in requirements.items() if row.get('required')} <= set(declared),
                f'missing required asset reference: {asset["asset_id"]}')
        for reference in declared.values():
            key = reference.get('reference_key')
            require(text(key) and key not in asset_refs, f'duplicate/invalid reference key: {key}')
            asset_refs[key] = reference
            relative = reference.get('path')
            require(relative in files and files[relative].get('role') == 'asset_image', f'missing asset reference: {key}')
            if reference.get('coverage_policy') == 'independent':
                require(PurePosixPath(relative).parts[0] == ASSET_DIRECTORIES[asset['kind']], f'wrong asset folder: {key}')
            else:
                require(reference.get('coverage_policy') == 'scene_reference' and relative.startswith('场景资产/'),
                        f'invalid scene coverage: {key}')
            require(PurePosixPath(relative).stem == reference.get('canonical_name'), f'canonical name mismatch: {key}')
            require(reference.get('coverage_policy') == requirements[key].get('coverage_policy'),
                    f'asset coverage policy mismatch: {key}')
    categories = manifest.get('asset_categories')
    require(isinstance(categories, dict), 'missing asset category declaration')
    for kind in ASSET_DIRECTORIES:
        count = sum(asset['kind'] == kind for asset in assets)
        require(categories.get(kind) == {'count': count, 'status': 'applicable' if count else 'not_applicable'},
                f'asset category count/status mismatch: {kind}')

    shots = _index(_rows(manifest.get('shots'), 'shots', nonempty=True), 'shot_id', 'shots')
    for order, shot in enumerate(shots.values(), 1):
        _integer(shot.get('duration_ms'), shot['shot_id'], positive=True)
        require(shot.get('order') == order and text(shot.get('scene_id')), f'invalid shot order/scene: {shot["shot_id"]}')
        require(isinstance(shot.get('asset_bindings', []), list),
                f'invalid asset bindings: {shot["shot_id"]}')
    segments = _index(_rows(manifest.get('segments'), 'segments', nonempty=True), 'video_id', 'segments')
    boards = _index(_rows(manifest.get('boards'), 'boards', nonempty=True), 'board_id', 'boards')
    quad_mode = 'segment_layout' in manifest
    if quad_mode:
        require(dynamic and manifest['segment_layout'] == quad.LAYOUT and
                files.get(quad.PATH, {}).get('role') == quad.ROLE, 'missing or invalid quad overview')
        quad.check_shots(shots.values())
    else:
        require(quad.PATH not in files, 'unexpected quad overview')
    max_source = manifest.get('source_shot_max_duration_ms')
    if 'source_shot_max_duration_ms' in manifest:
        require(type(max_source) is int and max_source == 30000
                and all(row['duration_ms'] <= max_source for row in shots.values()),
                'source shot exceeds locked 30-second maximum or invalid profile')
    approved_cues = None
    if delivery_cues.FIELD in manifest or any(p in files for p in (delivery_cues.SOURCE_PATH, delivery_cues.POST_PATH)):
        require(dynamic and manifest.get(delivery_cues.FIELD) == delivery_cues.PROTOCOL
                and files.get(delivery_cues.SOURCE_PATH, {}).get('role') == delivery_cues.SOURCE_ROLE,
                'invalid locked cue delivery protocol or missing approved source')
        try:
            cue_source = json.loads(package_path(root, delivery_cues.SOURCE_PATH).read_text(encoding='utf-8-sig'))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise FlowError('unreadable approved cue source') from exc
        approved_cues = delivery_cues.locked_cues(cue_source, list(shots.values()), list(segments.values()))
        expected_post = delivery_cues.post_text(approved_cues)
        if expected_post:
            require(files.get(delivery_cues.POST_PATH, {}).get('role') == delivery_cues.POST_ROLE
                    and texts.get(delivery_cues.POST_PATH) == expected_post.rstrip() + '\n',
                    'missing or altered approved post sound handoff')
        else:
            require(delivery_cues.POST_PATH not in files, 'unexpected approved post sound handoff')
    from .transition_routing import HANDOFF_PATH, HANDOFF_ROLE, PROTOCOL, handoff_text, in_segment, post_handles, route_edges
    transition_opt_in = 'transition_protocol' in manifest
    approved_routes = []
    if transition_opt_in:
        require(dynamic and manifest['transition_protocol'] == PROTOCOL, 'unknown delivery transition protocol')
        supplied_routes = _rows(manifest.get('transition_routes'), 'transition_routes')
        require(all(isinstance(r, dict) and isinstance(r.get('edge'), dict) for r in supplied_routes),
                'invalid delivery transition route')
        edges = [r['edge'] for r in supplied_routes]
        try:
            approved_routes = route_edges(edges, list(segments.values()))
        except (KeyError, TypeError, AttributeError) as exc:
            raise FlowError('invalid delivery transition inputs') from exc
        require(approved_routes == supplied_routes, 'delivery transition routing does not match segment boundaries')
        expected_handoff = handoff_text(approved_routes)
        if expected_handoff:
            require(manifest.get('transition_handoff_path') == HANDOFF_PATH
                    and files.get(HANDOFF_PATH, {}).get('role') == HANDOFF_ROLE
                    and texts.get(HANDOFF_PATH) == expected_handoff, 'cross-segment handoff missing or altered')
        else:
            require(HANDOFF_PATH not in files and 'transition_handoff_path' not in manifest,
                    'transition handoff without routed cross-segment cuts')
    else:
        require(not any(k in manifest for k in ('transition_routes', 'transition_handoff_path'))
                and HANDOFF_PATH not in files, 'transition fields without a delivery protocol')
    require({p for p, f in files.items() if f.get('role') == HANDOFF_ROLE} ==
            ({HANDOFF_PATH} if HANDOFF_PATH in files else set()), 'duplicate transition handoff payload')

    all_spans = {}
    approved_pairs = {(r['edge']['from_shot_id'], r['edge']['to_shot_id'])
                      for r in approved_routes if r['execution'] == 'generation'}
    references_by_segment = {}
    voice_references_by_segment = {}
    span_sequence = []
    for order, (video_id, segment) in enumerate(segments.items(), 1):
        require(segment.get('order') == order, f'invalid segment order: {video_id}')
        _check_timeline(segment, shots, all_spans)
        if limits is not None:
            require(segment.get('mode') == profile['selected_mode'], f'segment platform mode mismatch: {video_id}')
            continuous_take = segment.get('generation_style') == 'continuous_take'
            capacity = (limits.get('max_continuous_take_duration_ms', limits['max_duration_ms'])
                        if continuous_take else limits['max_duration_ms'])
            require(limits['min_duration_ms'] <= segment['generation_duration_ms'] <= capacity,
                    f'segment exceeds platform duration capacity: {video_id}')
            if continuous_take:
                require(len(segment['source_spans']) == 1,
                        f'continuous take must cover one source shot: {video_id}')
            require(limits['supports_multi_shot'] or len(segment['source_spans']) == 1,
                    f'multi-shot mode unsupported: {video_id}')
        if quad_mode:
            quad.check_segment(segment, shots, approved_pairs)
        else:
            require(len({shots[span['shot_id']]['scene_id'] for span in segment['source_spans']}) == 1,
                    f'segment crosses scenes: {video_id}')
        span_sequence.extend((shots[span['shot_id']]['order'], span['source_start_ms']) for span in segment['source_spans'])
        expected_base = f'分镜板/{video_id}/'
        required_segment_files = [('prompt_path', '_视频提示词.txt', 'video_prompt')]
        if not dynamic:
            required_segment_files.append(('mapping_path', '_参考图映射.txt', 'reference_mapping'))
        for field, suffix, role in required_segment_files:
            relative = segment.get(field)
            require(relative == expected_base + video_id + suffix and relative in texts
                    and files[relative].get('role') == role, f'missing {field}: {video_id}')
        prompt = texts[segment['prompt_path']]
        mapping = texts.get(segment.get('mapping_path'), '')
        if dynamic:
            require('mapping_path' not in segment, f'dynamic segment cannot include mapping file: {video_id}')
        refs = _rows(segment.get('references'), video_id + '.references')
        if limits is not None:
            require(len(refs) <= limits['max_images'], f'reference images exceed platform capacity: {video_id}')
        require([ref.get('planned_slot') for ref in refs] == list(range(1, len(refs) + 1)), f'invalid upload slots: {video_id}')
        ref_index = _index(refs, 'reference_key', video_id + '.references')
        for key, ref in ref_index.items():
            relative = ref.get('path')
            require(relative in files and files[relative].get('role') in
                    ('asset_image', 'board_image', 'segment_reference_image'),
                    f'missing segment reference: {video_id}/{key}')
            require(PurePosixPath(relative).parent.as_posix() == expected_base.rstrip('/'),
                    f'segment reference must be flat: {video_id}/{key}')
            stem = ref.get('canonical_name')
            if dynamic:
                stem = f"{ref['planned_slot']:02d}_{stem}"
            require(PurePosixPath(relative).stem == stem, f'wrong reference name: {video_id}/{key}')
            require(files[relative]['sha256'] == ref.get('sha256'), f'wrong reference revision: {video_id}/{key}')
            require(text(ref.get('role')), f'missing reference purpose: {video_id}/{key}')
            known = asset_refs.get(key) or boards.get(key)
            source_path = ref.get('source_path')
            require(known is not None and known.get('path') == source_path, f'unknown reference binding: {video_id}/{key}')
            expected_role = 'board_image' if key in boards else 'segment_reference_image'
            require(files[relative].get('role') == expected_role,
                    f'wrong segment reference role: {video_id}/{key}')
            is_scene = key in asset_refs and asset_refs[key].get('asset_kind') == 'space'
            if dynamic:
                require(not is_scene, f'dynamic prompt cannot bind a scene reference: {video_id}/{key}')
                continue
            if is_scene:
                tag_template = (manifest.get('platform_profile') or {}).get('limits', {}).get(
                    'image_tag_template', '@图片{slot}'
                )
                scene_tag = tag_template.format(slot=ref['planned_slot'])
                require(ref['canonical_name'] not in prompt
                        and not re.search(re.escape(scene_tag) + r'(?!\d)', prompt),
                        f'scene declaration must not enter video prompt: {video_id}/{key}')
                require(relative in mapping and ref['canonical_name'] in mapping,
                        f'scene mapping missing: {video_id}/{key}')
            else:
                require(ref['canonical_name'] in prompt and relative in mapping
                        and ref['canonical_name'] in mapping,
                        f'text/reference mismatch: {video_id}/{key}')
        character_ids = ({
            binding.get('asset_id')
            for span in segment['source_spans']
            for binding in shots[span['shot_id']].get('asset_bindings', [])
            if assets_by_id.get(binding.get('asset_id'), {}).get('kind') == 'character'
        } if dynamic else {
            key.split('.', 1)[0] for key in ref_index if key.startswith('CHAR')
        })
        require(all(text(value) for value in character_ids),
                f'invalid segment character inventory: {video_id}')
        require(segment.get('character_ids') == sorted(character_ids),
                f'segment character inventory mismatch: {video_id}')
        expected_scene_keys = {
            key for key in ref_index
            if key in asset_refs and asset_refs[key].get('asset_kind') == 'space'
        }
        require(set(segment.get('scene_reference_keys', [])) == expected_scene_keys,
                f'segment scene inventory mismatch: {video_id}')
        if dynamic:
            declarations = _rows(segment.get('storyboard_declarations'),
                                 video_id + '.storyboard_declarations', nonempty=True)
            expected_shots = [span['shot_id'] for span in segment['source_spans']]
            require([row.get('shot_id') for row in declarations] == expected_shots,
                    f'storyboard declaration coverage/order mismatch: {video_id}')
            require([row.get('planned_slot') for row in declarations] == list(range(1, len(declarations) + 1)),
                    f'storyboard declarations must lead upload order: {video_id}')
            board_refs = []
            for declaration, source_span in zip(declarations, segment['source_spans']):
                key = declaration.get('reference_key')
                require(key in boards and key in ref_index, f'unknown storyboard declaration: {video_id}/{key}')
                panels = boards[key].get('panels')
                require(isinstance(panels, list) and len(panels) == 1
                        and panels[0].get('span_id') == source_span['span_id'],
                        f'first frame binding mismatch: {video_id}/{key}')
                ref = ref_index[key]
                require(declaration.get('planned_slot') == ref.get('planned_slot')
                        and declaration.get('canonical_name') == ref.get('canonical_name'),
                        f'storyboard declaration binding mismatch: {video_id}/{key}')
                board_refs.append(ref)
            tag_template = (manifest.get('platform_profile') or {}).get('limits', {}).get(
                'image_tag_template', '@图片{slot}'
            )
            require(tag_template == '@图片{slot}', f'dynamic prompt tag template unsupported: {video_id}')
            expected_line = '，'.join(
                f'分镜{index}@图片{ref["planned_slot"]}' for index, ref in enumerate(board_refs, 1)
            )
            header, separator, body = prompt.partition('\n\n')
            require(separator and header.splitlines()[0] == expected_line,
                    f'invalid storyboard declaration line: {video_id}')
            require(not re.search(r'@图片\d+', body),
                    f'dynamic prompt body repeats image references: {video_id}')
            require(not re.search(r'@声音\d+', body),
                    f'dynamic prompt body repeats voice references: {video_id}')
            declared_keys = {row['reference_key'] for row in declarations}
            supplement_refs = [ref for ref in refs if ref['reference_key'] not in declared_keys]
            if supplement_refs:
                expected_supplement = '，'.join(
                    f'{ref.get("display_name", ref["canonical_name"])}@图片{ref["planned_slot"]}'
                    for ref in supplement_refs
                )
                require(expected_supplement in header.splitlines()[1:],
                        f'missing supplementary image declaration: {video_id}')
        voice_refs = _rows(segment.get('voice_references'), video_id + '.voice_references')
        dialogue_cues = _rows(segment.get('dialogue_cues'), video_id + '.dialogue_cues')
        voice_ref_index = _index(voice_refs, 'voice_id', video_id + '.voice_references')
        cue_ids = set()
        segment_voice_paths = set()
        if dynamic:
            header, separator, body = prompt.partition('\n\n')
            require(separator, f'missing dynamic prompt header: {video_id}')
        else:
            if manifest['voice_reference_status'] == 'provided' and not prompt.startswith('声音参考声明：'):
                raise FlowError(f'missing voice declaration: {video_id}')
            header, separator, body = prompt.partition('素材声明：')
            require(separator or manifest['voice_reference_status'] == 'not_provided',
                    f'missing image declaration after voice declaration: {video_id}')
        for voice_id, voice in voice_ref_index.items():
            known_voice = voice_index.get(voice_id)
            require(known_voice is not None, f'unknown segment voice: {video_id}/{voice_id}')
            relative = voice.get('path')
            require(relative in files and files[relative].get('role') == 'segment_voice_reference',
                    f'missing segment voice: {video_id}/{voice_id}')
            require(PurePosixPath(relative).parent.as_posix() == expected_base.rstrip('/'),
                    f'segment voice must be flat: {video_id}/{voice_id}')
            stem = voice.get('canonical_name')
            if dynamic:
                stem = f'{len(segment_voice_paths)+1:02d}_{stem}'
            require(PurePosixPath(relative).stem == stem, f'wrong segment voice name: {video_id}/{voice_id}')
            require(voice.get('source_path') == known_voice.get('path')
                    and voice.get('sha256') == known_voice.get('sha256'),
                    f'segment voice source mismatch: {video_id}/{voice_id}')
            require(files[relative]['sha256'] == voice.get('sha256'),
                    f'wrong segment voice hash: {video_id}/{voice_id}')
            if dynamic:
                voice_slot = len(segment_voice_paths) + 1
                require(f'{voice.get("speaker_id")}@声音{voice_slot}' in header,
                        f'voice declaration missing: {video_id}/{voice_id}')
            else:
                require(voice.get('canonical_name') in header
                        and voice.get('speaker_id') in header and relative in mapping,
                        f'voice text/mapping mismatch: {video_id}/{voice_id}')
            segment_voice_paths.add(relative)
        if dynamic:
            lines = [expected_line]
            if supplement_refs:
                lines.append(expected_supplement)
            if voice_refs:
                lines.append('，'.join(f"{voice['speaker_id']}@声音{i}" for i, voice in enumerate(voice_refs, 1)))
            require(header.splitlines() == lines and '@' not in body and '[说话人' not in body,
                    f'invalid or repeated dynamic declarations: {video_id}')
            captions = re.findall(r'【([^｜】]+)｜([^｜】]+)', body)
            expected = []
            n = 0
            for row in segment['timeline']:
                if 'span_id' in row:
                    n += 1
                expected.append((f"{row['local_start_ms']/1000:g}–{row['local_end_ms']/1000:g}秒",
                                 f'分镜{n}' if 'span_id' in row else '补时'))
            require(captions == expected, f'prompt time or shot order mismatch: {video_id}')
        if transition_opt_in:
            from .dynamic_prompts import no_authored_cut
            from .transition_routing import row_parts
            require(segment.get('transition_edges') == in_segment(approved_routes, video_id)
                    and segment.get('transition_handles') == post_handles(approved_routes, video_id),
                    f'prompt transition scope mismatch: {video_id}')
            rendered_lines = body.splitlines()
            require(len(rendered_lines) == len(segment['timeline']), f'unexpected transition text: {video_id}')
            for line, timeline_row in zip(rendered_lines, segment['timeline']):
                if 'span_id' not in timeline_row:
                    require(line.endswith('】保持结束姿态，不新增动作或对白。'),
                            f'transition cannot be inserted into padding: {video_id}')
                    continue
                prefix, ending, _ = row_parts(segment, timeline_row['span_id'])
                caption, sep, action = line.partition('】')
                require(sep and (not prefix or action.startswith(prefix))
                        and (not ending or action.endswith(ending)),
                        f'prompt no longer contains approved transition cues: {video_id}')
                core = action[len(prefix): len(action)-len(ending) if ending else None]
                require(text(core) and no_authored_cut(core, caption),
                        f'duplicate or unapproved transition text: {video_id}')
        else:
            require('transition_edges' not in segment and 'transition_handles' not in segment,
                    f'prompt transition fields without a delivery protocol: {video_id}')

        if approved_cues is not None:
            locked_for_video = [c for c in approved_cues if c['video_id'] == video_id]
            require(segment.get('locked_cues') == locked_for_video, f'approved cue inventory mismatch: {video_id}')
            delivery_cues.check_prompt(prompt, segment, locked_for_video)
        else:
            require('locked_cues' not in segment, f'locked cues without delivery protocol: {video_id}')
        if dynamic and manifest.get('frame_contract') == 'scoped_v1':
            from .voice_handoff import check_attributed_cues
            check_attributed_cues(body, segment, dialogue_cues)
        active_voice_ids = set()
        for cue in dialogue_cues:
            cue_id = cue.get('cue_id')
            require(text(cue_id) and cue_id not in cue_ids,
                    f'duplicate/invalid dialogue cue: {video_id}')
            cue_ids.add(cue_id)
            require(text(cue.get('speaker_id')) and text(cue.get('text')),
                    f'invalid dialogue cue: {video_id}/{cue_id}')
            if dynamic:
                fragments = [s.strip() for s in re.split(r'(?<=[。！？])|(?<=——)|(?<=…)', cue['text']) if s.strip()]
                require(cue['text'] in body or (fragments and all(s in body for s in fragments)),
                        f'incomplete inline dialogue: {video_id}/{cue_id}')
            else:
                body = prompt.partition('素材声明：')[2]
            speaker_label = f'[说话人：{cue["speaker_id"]}]'
            found_fragment = False
            for fragment in speech_fragments(cue['text']):
                quoted = f'“{fragment}”'
                cursor = 0
                while True:
                    position = body.find(quoted, cursor)
                    if position < 0:
                        break
                    found_fragment = True
                    if not dynamic:
                        prefix = body[max(0, position - len(speaker_label)):position]
                        require(prefix == speaker_label,
                                f'dialogue speaker missing: {video_id}/{cue_id}/{fragment}')
                    cursor = position + len(quoted)
            require(found_fragment, f'dialogue quote missing from prompt body: {video_id}/{cue_id}')
            voice_id = cue.get('voice_id')
            if voice_id:
                require(voice_id in voice_ref_index,
                        f'dialogue voice missing from segment: {video_id}/{cue_id}')
                active_voice_ids.add(voice_id)
        expected_voice_ids = active_voice_ids | {
            voice_id for voice_id, voice in voice_index.items()
            if voice.get('character_id') in character_ids
        }
        require(set(voice_ref_index) == expected_voice_ids,
                f'segment character voice inventory mismatch: {video_id}')
        segment_folder = root / expected_base
        require(not any(entry.is_dir() for entry in segment_folder.iterdir()),
                f'segment folder must be flat: {video_id}')
        expected_segment_files = {
            segment['prompt_path'],
            *(ref['path'] for ref in refs),
            *segment_voice_paths,
        }
        if not dynamic:
            expected_segment_files.add(segment['mapping_path'])
        actual_segment_files = {
            entry.relative_to(root).as_posix()
            for entry in segment_folder.iterdir()
            if entry.is_file()
        }
        require(actual_segment_files == expected_segment_files,
                f'segment folder inventory mismatch: {video_id}')
        references_by_segment[video_id] = ref_index
        voice_references_by_segment[video_id] = voice_ref_index
    require(span_sequence == sorted(span_sequence), 'source shot order changed')
    by_shot = defaultdict(list)
    for span in all_spans.values():
        by_shot[span['shot_id']].append((span['source_start_ms'], span['source_end_ms']))
    require(set(by_shot) == set(shots), 'source shots not fully covered')
    for shot_id, ranges in by_shot.items():
        cursor = 0
        for start, end in sorted(ranges):
            require(start == cursor, f'source shot gap/overlap: {shot_id}')
            cursor = end
        require(cursor == shots[shot_id]['duration_ms'], f'source shot duration mismatch: {shot_id}')
    covered = set()
    panel_ids = set()
    max_panels = _integer(manifest.get('board_max_panels'), 'board_max_panels', positive=True)
    require(max_panels <= 4, 'board panel limit exceeds contract')
    for board_id, board in boards.items():
        video_id = board.get('video_id')
        require(video_id in segments, f'unknown board segment: {board_id}')
        relative = board.get('path')
        require(relative in files and files[relative].get('role') == 'board_image', f'missing board image: {board_id}')
        require(relative.startswith(f'分镜板/{video_id}/'), f'wrong board folder: {board_id}')
        require(board.get('kind') in ('panel_sheet', 'single_frame'), f'invalid board kind: {board_id}')
        panels = _rows(board.get('panels'), board_id + '.panels', nonempty=True)
        require(len(panels) <= max_panels and (board['kind'] != 'single_frame' or len(panels) == 1),
                f'invalid panel count: {board_id}')
        require(board.get('reading_order') == [p.get('panel_id') for p in panels], f'board reading order mismatch: {board_id}')
        local_order = {span['span_id']: index for index, span in enumerate(segments[video_id]['source_spans'])}
        panel_order = []
        for panel in panels:
            panel_id = panel.get('panel_id')
            require(text(panel_id) and panel_id not in panel_ids, f'duplicate/invalid panel_id: {board_id}')
            panel_ids.add(panel_id)
            span = all_spans.get(panel.get('span_id'))
            require(span is not None and span['video_id'] == video_id, f'wrong board span: {board_id}')
            moment = _integer(panel.get('source_time_ms'), board_id + '.source_time')
            require(span['source_start_ms'] <= moment < span['source_end_ms'], f'board moment outside span: {board_id}')
            if dynamic:
                require(board['kind'] == 'single_frame' and panel['span_id'] not in covered
                        and panel.get('frame_role') == 'first_frame' and moment == span['source_start_ms'],
                        f'invalid dynamic first frame: {board_id}')
            covered.add(panel['span_id'])
            panel_order.append((local_order[panel['span_id']], moment))
        require(panel_order == sorted(panel_order), f'board panel order changed: {board_id}')
        matching = [ref for ref in references_by_segment[video_id].values() if ref['path'] == relative]
        require(matching, f'board not referenced by prompt: {board_id}')
        if board['kind'] != 'single_frame':
            require(not any(ref['role'] in ('first_frame', 'last_frame') for ref in matching),
                    f'multi-panel board used as frame: {board_id}')
    require(covered == set(all_spans), 'board coverage mismatch')
    if quad_mode:
        require(texts.get(quad.PATH) == quad.overview(manifest), 'quad overview differs from segment evidence')
    image_roles = ('asset_image', 'board_image', 'segment_reference_image')
    segment_reference_paths = {
        ref['path']
        for refs in references_by_segment.values()
        for ref in refs.values()
    }
    require({row['path'] for row in files.values() if row.get('role') in image_roles} ==
            {ref['path'] for ref in asset_refs.values()}
            | {board['path'] for board in boards.values()}
            | segment_reference_paths,
            'unregistered image payload')
    audio_roles = ('voice_reference', 'segment_voice_reference')
    segment_voice_paths = {
        voice['path']
        for refs in voice_references_by_segment.values()
        for voice in refs.values()
    }
    require({row['path'] for row in files.values() if row.get('role') in audio_roles} ==
            {voice['path'] for voice in voices} | segment_voice_paths,
            'unregistered voice payload')
    return {'schema_version': '0.2.0', 'passed': True, 'scope': 'portable_package_mechanical',
            'files_checked': len(files), 'images_decoded': image_count,
            'voice_references_checked': len(voices), 'audio_files_checked': audio_count,
            'segments_checked': len(segments),
            **({'transition_edges_checked': len(approved_routes),
                'cross_segment_edges_checked': sum(r['execution'] == 'post' for r in approved_routes)}
               if transition_opt_in else {}),
            'platform_binding_status': 'pending', 'external_result_status': 'unverified',
            'creative_quality_verified': False, 'synthetic': manifest['synthetic'],
            'platform_capacity_checked': limits is not None,
            **({'locked_cues_checked': len(approved_cues),
               'approved_post_sounds_checked': sum(c['delivery'] == 'post' for c in approved_cues)}
               if approved_cues is not None else {})}
