"""Portable target handoffs compiled from the same accepted production export."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import re
import shutil
import uuid

from . import delivery_cues
from .contracts import require
from .delivery import export_production_package
from .delivery_validation import MANIFEST_PATH, REPORT_PATH, file_hash, package_path
from .preview import render_preview
from .prompts import reference_text
from .storage import write
from .target_validation import (
    TARGET_SCHEMA, audio_handoff, body_hash, segment_instructions, target_status,
    verify_target_package,
)


def _neutral_direction(body, image_tag):
    """Preserve the accepted text, changing only platform-specific tag syntax."""
    def neutralize(value, tag, label):
        prefix, suffix = tag.split('{slot}')
        return re.sub(re.escape(prefix) + r'([0-9]+)' + re.escape(suffix),
                      lambda m: f'〔{label}{m[1]}〕', value)
    body = neutralize(body, image_tag, '素材')
    return neutralize(body, '@声音{slot}', '声音参考').strip()


def export_target_package(run, artifacts, destination, config, *, target='universal'):
    """Build a verified local handoff, without submitting to either platform."""
    require(target in ('universal', 'kling'), f'unsupported target exporter: {target}')
    run, output = Path(run).resolve(), Path(destination).absolute()
    require(not output.exists() and not output.is_symlink(), 'delivery destination already exists; export must never overwrite')
    require(output.parent.is_dir(), 'delivery destination parent must exist')
    require(not output.resolve().is_relative_to(run / 'artifacts'), 'delivery cannot overwrite artifact storage')
    encoding = config['production']['delivery'].get('text_encoding', 'utf-8-sig')
    temporary = output.with_name(output.name + '.tmp-' + uuid.uuid4().hex)
    temporary.mkdir(exist_ok=False)
    try:
        # One authority for coverage, voice selection, reviewed first frames,
        # transitions and direction. This verified snapshot is not delivered twice.
        source_root = temporary / '_source'
        source = export_production_package(run, artifacts, source_root, config)['manifest']
        source_files = {row['path']: row for row in source['files']}
        prompt_index = {row['video_id']: row for row in artifacts['video_prompts']['items']}
        image_tag = source.get('platform_profile', {}).get('limits', {}).get('image_tag_template', '@图片{slot}')
        files, primary_paths, overrides = {}, {}, {}

        def register(relative, role, metadata=None):
            dest = package_path(temporary, relative)
            files[relative] = {**(metadata or {}), 'path': relative, 'role': role,
                               'size': dest.stat().st_size, 'sha256': file_hash(dest)}

        def target_file(relative):
            require(relative not in files, f'duplicate delivery file: {relative}')
            dest = package_path(temporary, relative, exists=False)
            dest.parent.mkdir(parents=True, exist_ok=True)
            return dest

        def add_text(relative, body, role):
            target_file(relative).write_text(body.rstrip() + '\n', encoding=encoding)
            register(relative, role)

        def add_json(relative, value, role):
            write(target_file(relative), value)
            register(relative, role)

        def copy(relative, dest_rel, role=None):
            original = source_files[relative]
            src = package_path(source_root, relative)
            dest = target_file(dest_rel)
            shutil.copyfile(src, dest)
            metadata = {key: original[key] for key in ('width', 'height', 'format', 'duration_ms') if key in original}
            register(dest_rel, role or original['role'], metadata)
            require(files[dest_rel]['sha256'] == original['sha256'], f'copy hash mismatch: {dest_rel}')
            return dest_rel

        def primary(relative, destination):
            if relative not in primary_paths:
                primary_paths[relative] = copy(relative, destination)
            return primary_paths[relative]

        copy('剧本.txt', '01_剧本与风格/剧本.txt', 'story_text')
        style = artifacts['style']['items']
        add_text('01_剧本与风格/视觉风格.txt',
                 '\n'.join(f"[{r['id']}] {r['axis']}：{r['rule']}（动机：{r['story_reason']}）" for r in style),
                 'style_text')
        copy('详细分镜.txt', '02_分镜与剪辑/详细分镜.txt', 'storyboard_text')
        add_json('02_分镜与剪辑/分镜数据.json', artifacts['storyboard'], 'storyboard_json')
        sound = artifacts['edit_sound']['items']
        add_text('02_分镜与剪辑/声画剪辑表.txt', '\n'.join(
            f"{r['shot_id']} | 剪辑：{r['picture_cut']} | 声画：{r['sound']} | 动机：{r['motivation']}" for r in sound
        ), 'edit_sound_text')
        if source.get('transition_handoff_path'):
            copy(source['transition_handoff_path'], source['transition_handoff_path'])
        if delivery_cues.FIELD in source:
            require(source[delivery_cues.FIELD] == delivery_cues.PROTOCOL, 'unsupported approved cue protocol')
            copy(delivery_cues.SOURCE_PATH, delivery_cues.SOURCE_PATH)
            if delivery_cues.POST_PATH in source_files:
                copy(delivery_cues.POST_PATH, delivery_cues.POST_PATH)

        assets = []
        for asset in source['assets']:
            refs = []
            for row in asset['references']:
                path = primary(row['path'], f"03_视觉资产库/{row['path']}")
                refs.append({**row, 'path': path})
                overrides[row['reference_key']] = temporary / path
            assets.append({**asset, 'references': refs})
        add_json('03_视觉资产库/资产清单.json', artifacts['assets'], 'assets_json')

        boards = []
        board_media = {row.get('board_id', row['item']): row for row in artifacts['board_media']['items']}
        for board in source['boards']:
            row = board_media[board['board_id']]
            suffix = PurePosixPath(board['path']).suffix
            path = primary(board['path'], f"04_逐镜首帧/{row['canonical_name']}{suffix}")
            boards.append({**board, 'path': path})
            overrides[board['board_id']] = temporary / path

        voices = []
        for voice in source['voice_references']:
            path = primary(voice['path'], voice['path'])
            voices.append({**voice, 'path': path})

        shots = {row['id']: row for row in artifacts['storyboard']['items']}
        segments = []
        for src in source['segments']:
            vid = src['video_id']
            vp = prompt_index[vid]
            seg_dir = f'05_视频片段/{vid}'
            refs = []
            for row in src['references']:
                suffix = PurePosixPath(row['path']).suffix
                fname = f"{row['planned_slot']:02d}_{row['canonical_name']}{suffix}"
                path = copy(row['path'], f'{seg_dir}/{fname}', 'segment_media')
                refs.append({**row, 'source_path': primary_paths[row['source_path']], 'path': path,
                             'slot': row['planned_slot'], 'file': fname})
            segment_voices = []
            for index, row in enumerate(src['voice_references'], 1):
                name = f"{index:02d}_{row['canonical_name']}.mp3"
                path = copy(row['path'], f'{seg_dir}/{name}', 'segment_voice_reference')
                segment_voices.append({**row, 'source_path': primary_paths[row['source_path']],
                                       'path': path, 'slot': index, 'file': name})

            canon = package_path(source_root, src['prompt_path']).read_text(encoding='utf-8-sig')
            direction = _neutral_direction(canon, image_tag)

            def sound_text(value):
                return reference_text(value, vp['references'], '〔素材{slot}〕')

            audio_plan = {
                'source_delivery': vp['audio_delivery'],
                'direction': sound_text(vp.get('audio') or '') or None,
                'timeline': [
                    {**row, 'sound': sound_text(authored['sound'])}
                    for row, authored in zip(src['timeline'], vp['timeline']) if row.get('span_id')
                ],
            }
            stem = f'{vid}_kling提示词.txt' if target == 'kling' else f'{vid}_通用提示词.md'
            segment = {k: v for k, v in src.items() if k not in ('prompt_path', 'mapping_path')}
            segment.update({
                'duration_ms': src['generation_duration_ms'],
                'camera_positions': [
                    dict(shot_id=span['shot_id'], span_id=span['span_id'],
                         shot_size=shots[span['shot_id']]['shot_size'],
                         camera_position=shots[span['shot_id']]['camera_position'])
                    for span in src['source_spans']
                ],
                'prompt_path': f'{seg_dir}/{stem}',
                'direction_sha256': body_hash(direction),
                'references': refs,
                'voice_references': segment_voices,
                'audio_plan': audio_plan,
                'audio_handoff_path': f'{seg_dir}/{vid}_声音与对白交接.txt',
            })
            add_text(segment['prompt_path'], segment_instructions(target, segment) + direction,
                     'kling_prompt' if target == 'kling' else 'universal_prompt')
            add_text(segment['audio_handoff_path'], audio_handoff(segment), 'segment_audio_handoff')
            segments.append(segment)

        preview_dest = target_file('00_审片看板.html')
        render_preview(run, out=preview_dest, image_overrides=overrides)
        register('00_审片看板.html', 'visual_review_board')

        checks = target_status(target)
        overview = [
            f'目标：{target} 本地制作交接',
            '状态：仅离线校验。未在平台上传、绑定、生成或验收。',
            '交接包中的素材槽位不是平台标签；请核对实际版本、能力和上传槽位。',
            '保留原计划的时长、接点和构图，不按未核实的平台上限自动拆分。',
            '声音参考仅供音色，比对本段对白时码；如果目标不支持原生绑定，请按声音与对白交接重新配音。',
        ]
        if source.get('transition_handoff_path'):
            overview.append('跨段接点与声桥必须按《剪辑交接.txt》后期制作，不重复粘贴给生成模型。')
        if delivery_cues.POST_PATH in source_files:
            overview.append('已锁定的后期声音请看《声音后期交接.txt》，不要写入生成提示词。')
        add_text('交付说明.txt', '\n'.join(overview), 'delivery_list')
        manifest = {
            'schema_version': TARGET_SCHEMA, 'target': target, 'package_id': output.name,
            'title': artifacts['brief'].get('title', ''), 'style': artifacts['brief'].get('style', ''),
            'capability_tier': artifacts.get('route', {}).get('capability_tier', 'specialized'),
            'synthetic': source['synthetic'], 'external_video_result': 'unverified',
            **checks,
            'source_content_hashes': source['source_content_hashes'],
            'source_platform_profile': source.get('platform_profile'),
            'source_prompt_style': source['prompt_style'],
            'shots': source['shots'], 'assets': assets, 'boards': boards,
            'voice_reference_status': source['voice_reference_status'],
            'voice_references': voices, 'segments': segments,
            **{key: source[key] for key in (
                'transition_protocol', 'transition_routes', 'transition_handoff_path',
                'source_shot_max_duration_ms', 'segment_layout', 'frame_contract', delivery_cues.FIELD,
            ) if key in source},
            'files': [files[k] for k in sorted(files)],
        }
        shutil.rmtree(source_root)
        write(package_path(temporary, MANIFEST_PATH, exists=False), manifest)
        report = verify_target_package(temporary)
        write(package_path(temporary, REPORT_PATH, exists=False), report)
        require(not output.exists() and not output.is_symlink(), 'delivery destination created during export')
        temporary.rename(output)
        return {'package': str(output), 'target': target, 'manifest': manifest, 'validation': report}
    except BaseException:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise
