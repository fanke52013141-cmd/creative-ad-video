"""Pluggable platform target exporters (universal asset pack & Kling-style pack) built on the Video Flow IR."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import uuid

from .contracts import FlowError, require
from .delivery import _story_text, _storyboard_text, _seconds
from .delivery_validation import ASSET_DIRECTORIES, file_hash, inspect_image
from .preview import render_preview
from .storage import inside


def export_target_package(run, artifacts, destination, config, *, target='universal'):
    """Export an accepted v0.2 run into a platform-agnostic ('universal') or Kling ('kling') asset pack."""
    require(target in ('universal', 'kling'), f'unsupported target exporter: {target}')
    run = Path(run).resolve()
    output = Path(destination).resolve()
    require(not output.exists(), 'delivery destination already exists; export must never overwrite')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.parent / (output.name + '.tmp-' + uuid.uuid4().hex)
    temporary.mkdir(parents=True, exist_ok=False)
    try:
        brief = artifacts['brief']
        route = artifacts.get('route', {})
        story = artifacts['story']['items']
        style = artifacts['style']['items']
        shots = artifacts['storyboard']['items']
        assets = artifacts['assets']['items']
        edit_sound = artifacts['edit_sound']['items']
        plan = artifacts['production_plan']
        asset_media = {r.get('reference_key', r['item']): r for r in artifacts['asset_media']['items']}
        board_media = {r.get('board_id', r['item']): r for r in artifacts['board_media']['items']}
        prompts = {r.get('video_id', r['item']): r for r in artifacts['video_prompts']['items']}
        encoding = config['production']['delivery'].get('text_encoding', 'utf-8-sig')

        manifest_files = {}

        def add_text(rel, content, role):
            dest = temporary / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content.rstrip('\n') + '\n', encoding=encoding)
            manifest_files[rel] = {'path': rel, 'role': role, 'size': dest.stat().st_size, 'sha256': file_hash(dest)}

        def add_json(rel, data, role):
            dest = temporary / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            manifest_files[rel] = {'path': rel, 'role': role, 'size': dest.stat().st_size, 'sha256': file_hash(dest)}

        def add_image(src_rel, expected_sha, dest_rel, role):
            src = inside(run, src_rel, True)
            require(file_hash(src) == expected_sha, f'source image hash mismatch: {src_rel}')
            dest = temporary / dest_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            info = inspect_image(dest)
            manifest_files[dest_rel] = {'path': dest_rel, 'role': role, 'size': dest.stat().st_size,
                                        'sha256': file_hash(dest), **info}
            return info

        # 1. Text preproduction documents
        add_text('01_剧本与风格/剧本.txt', _story_text(story), 'story_text')
        style_lines = [f"[{row['id']}] {row['axis']}：{row['rule']}（动机：{row['story_reason']}）" for row in style]
        add_text('01_剧本与风格/视觉风格.txt', '\n'.join(style_lines), 'style_text')
        add_text('02_分镜与剪辑/详细分镜.txt', _storyboard_text(shots), 'storyboard_text')
        add_json('02_分镜与剪辑/分镜数据.json', artifacts['storyboard'], 'storyboard_json')
        sound_lines = [f"{r['shot_id']} | 剪辑：{r['picture_cut']} | 声画：{r['sound']} | 动机：{r['motivation']}" for r in edit_sound]
        add_text('02_分镜与剪辑/声画剪辑表.txt', '\n'.join(sound_lines), 'edit_sound_text')

        # 2. Visual asset library
        asset_by_key = {}
        for asset in assets:
            folder = ASSET_DIRECTORIES.get(asset['kind'], '其他资产')
            for req in asset.get('media_requirements', []):
                if not req.get('required', True):
                    continue
                key = req['reference_key']
                row = asset_media[key]
                dest_rel = f"03_视觉资产库/{folder}/{row['canonical_name']}.png"
                add_image(row['file'], row['sha256'], dest_rel, f"asset_{asset['kind']}")
                asset_by_key[key] = {'path': dest_rel, 'row': row, 'asset': asset}
        add_json('03_视觉资产库/资产清单.json', artifacts['assets'], 'assets_json')

        # 3. Independent first frames
        board_by_id = {}
        for board in plan['boards']:
            bid = board['board_id']
            row = board_media[bid]
            dest_rel = f"04_逐镜首帧/{row['canonical_name']}.png"
            add_image(row['file'], row['sha256'], dest_rel, 'opening_frame')
            board_by_id[bid] = {'path': dest_rel, 'row': row, 'board': board}

        # 4. Target-specific segment folders & prompts
        shot_map = {s['id']: s for s in shots}
        segments_out = []
        for seg in plan['segments']:
            vid = seg['video_id']
            vp = prompts[vid]
            seg_dir = f'05_视频片段/{vid}'
            copied_refs = []
            for idx, ref in enumerate(vp.get('references', []), 1):
                rkey = ref['reference_key']
                src_row = board_media.get(rkey) or asset_media.get(rkey)
                if not src_row:
                    continue
                fname = f"{idx:02d}_{src_row['canonical_name']}.png"
                local_rel = f'{seg_dir}/{fname}'
                add_image(src_row['file'], src_row['sha256'], local_rel, 'segment_media')
                copied_refs.append({'slot': idx, 'reference_key': rkey, 'file': fname, 'role': ref.get('role', '')})

            if target == 'kling':
                lines = [
                    f'【可灵 Kling 片段交接：{vid}】',
                    f"目标时长：{_seconds(seg['generation_duration_ms'])}秒（超过单次 10 秒上限时请按下方镜头时间点分段生成）",
                    '参考素材：',
                    *[f"- 槽位{r['slot']}：{r['file']}（{r['role']}）" for r in copied_refs],
                    '',
                    '镜头运动与表演指令：',
                ]
                for row in vp.get('timeline', []):
                    t0, t1 = _seconds(row['local_start_ms']), _seconds(row['local_end_ms'])
                    if row.get('padding_id'):
                        lines.append(f"[{t0}-{t1}s] 保持当前结束姿态与自然呼吸感。")
                    else:
                        sh = shot_map.get(next((sp['shot_id'] for sp in seg['source_spans'] if sp['span_id'] == row.get('span_id')), ''), {})
                        cam = row.get('camera') or sh.get('primary_camera_motion', '')
                        lines.append(f"[{t0}-{t1}s | {sh.get('shot_size', '')} · {cam}] {row.get('action', '')}")
                        if row.get('sound'):
                            lines.append(f"  同步声画：{row['sound']}")
                prompt_rel = f'{seg_dir}/{vid}_kling提示词.txt'
                add_text(prompt_rel, '\n'.join(lines), 'kling_prompt')
            else:
                lines = [
                    f'# 通用视频片段资产：{vid}',
                    f"- 目标时长：{_seconds(seg['generation_duration_ms'])}秒",
                    f"- 风格：{brief.get('style', '')} | 画幅：{brief.get('distribution', '')}",
                    '',
                    '## 绑定视觉素材（已复制至本目录）',
                    *[f"- `{r['file']}` — {r['reference_key']}（{r['role']}）" for r in copied_refs],
                    '',
                    '## 逐镜动作与声画时间线',
                ]
                for row in vp.get('timeline', []):
                    t0, t1 = _seconds(row['local_start_ms']), _seconds(row['local_end_ms'])
                    if row.get('padding_id'):
                        lines.append(f"- **{t0}–{t1}秒（补时）**：保持结束姿态。")
                    else:
                        lines.append(f"- **{t0}–{t1}秒** | 运镜：{row.get('camera', '')} | 动作：{row.get('action', '')}")
                        if row.get('sound'):
                            lines.append(f"  - 声音：{row['sound']}")
                lines += ['', '## 原始动态提示词参考', vp.get('prompt', '')]
                prompt_rel = f'{seg_dir}/{vid}_通用提示词.md'
                add_text(prompt_rel, '\n'.join(lines), 'universal_prompt')
            segments_out.append({'video_id': vid, 'prompt_path': prompt_rel, 'duration_ms': seg['generation_duration_ms'],
                                 'references': copied_refs})

        # 5. Embedded portable visual HTML review board inside the package
        preview_dest = temporary / '00_审片看板.html'
        overrides = {k: temporary / v['path'] for k, v in asset_by_key.items()}
        overrides.update({k: temporary / v['path'] for k, v in board_by_id.items()})
        render_preview(run, out=preview_dest, image_overrides=overrides)
        manifest_files['00_审片看板.html'] = {
            'path': '00_审片看板.html', 'role': 'visual_review_board',
            'size': preview_dest.stat().st_size, 'sha256': file_hash(preview_dest),
        }

        manifest = {
            'schema_version': '0.2.0',
            'target': target,
            'package_id': output.name,
            'title': brief.get('title', ''),
            'style': brief.get('style', ''),
            'capability_tier': route.get('capability_tier', 'specialized'),
            'synthetic': bool(config['provider'].get('test_only')),
            'external_video_result': 'unverified',
            'segments': segments_out,
            'files': [manifest_files[k] for k in sorted(manifest_files)],
        }
        add_json('_校验/manifest.json', manifest, 'manifest')
        require(not output.exists(), 'delivery destination created during export')
        temporary.rename(output)
        return {'package': str(output), 'target': target, 'manifest': manifest}
    except BaseException:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise
