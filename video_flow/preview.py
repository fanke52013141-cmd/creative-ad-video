"""Generate a standalone visual HTML review board for any Video Flow run."""
from __future__ import annotations

from html import escape
import os
from pathlib import Path

from .frame_scope import binding_view, scoped
from .storage import read, inside


def _sec(ms):
    if isinstance(ms, (int, float)):
        return f'{ms / 1000:.3f}'.rstrip('0').rstrip('.') + 's'
    return ''


def _rel_src(html_dir, file_path):
    try:
        rel = os.path.relpath(file_path, html_dir).replace('\\', '/')
        return rel
    except ValueError:
        return Path(file_path).resolve().as_uri()


def _badge(status):
    colors = {
        'accepted': '#16a34a',
        'quality_passed': '#0d9488',
        'awaiting_approval': '#d97706',
        'in_progress': '#2563eb',
        'running': '#2563eb',
        'dispatched': '#7c3aed',
        'submitted': '#0891b2',
        'needs_input': '#dc2626',
        'tool_blocked': '#dc2626',
        'pending': '#475569',
    }
    bg = colors.get(status, '#475569')
    return f'<span class="badge" style="background:{bg}">{escape(str(status))}</span>'


def _load_artifact(run, state, name):
    ref = state['artifacts'].get(name)
    if not ref:
        return None
    path = inside(run, ref['path'], True)
    return read(path)


def _span_views(shot, assets, start, scoped_frames):
    """Report approved views for this start, not for the whole source shot."""
    if start and not scoped_frames:
        return '此切点未锁定可见视图'
    labels, known = [], False
    for bind in shot.get('asset_bindings', []):
        aid = bind['asset_id']
        asset = assets.get(aid)
        if asset is None or type(bind.get('visible_in_first_frame')) is not bool:
            continue
        known = True
        if scoped_frames:
            visible, view = binding_view(shot, bind, asset, start)
        else:
            visible, view = bind['visible_in_first_frame'], bind.get('first_frame_view')
        if visible:
            available = {r['view'] for r in asset.get('media_requirements', [])
                         if r.get('required', True) and r['state_id'] == bind['state_id']}
            view = view or (next(iter(available)) if len(available) == 1 else '未指定单一视图')
            labels.append(f'{aid}.{bind["state_id"]} · {view}')
    return '；'.join(labels) if labels else ('无已标可见资产' if known else '未登记可见视图')


def _span_cards(plan, storyboard, assets, board_imgs, observations, resolve_img, scoped_frames,
                *, item_states=None, review_status=None):
    """Build one review card per planned span; a missing sibling remains visible."""
    shots = {shot['id']: shot for shot in storyboard.get('items', [])}
    by_asset = {asset['id']: asset for asset in assets.get('items', [])}
    by_span = {}
    for board in plan.get('boards', []):
        for panel in board.get('panels', []):
            by_span.setdefault((board.get('video_id'), panel.get('span_id')), []).append((board, panel))
    cards = []
    item_states = item_states or {}
    for segment in plan.get('segments', []):
        vid = segment['video_id']
        for span in segment.get('source_spans', []):
            span_id, sid = span['span_id'], span['shot_id']
            start, end = span['source_start_ms'], span['source_end_ms']
            shot = shots.get(sid, {})
            linked = by_span.get((vid, span_id), [])
            images, notes, pose = [], [], None
            for board, panel in linked:
                bid = board['board_id']
                single = board.get('kind') == 'single_frame' and panel.get('frame_role') == 'first_frame'
                if single and panel.get('source_time_ms') == start:
                    pose = panel.get('composition')
                label = '首帧' if single else '整板（非本切片独立首帧）'
                media = board_imgs.get(bid)
                src = resolve_img(bid, media)
                if not src:
                    cell_status = (item_states.get(bid) or {}).get('status')
                    state_label = {'blocked': '生成受阻', 'needs_input': '待补资料',
                                   'tool_blocked': '工具受阻', 'dispatched': '已派发',
                                   'running': '生成中'}.get(cell_status, '待生成')
                    images.append(f'<div class="placeholder">{state_label}：{escape(bid)} · {label}</div>')
                    continue
                row = observations.get(bid, {})
                reviewed = bool(media and media.get('sha256')
                                and media['sha256'] == row.get('media_sha256') and row.get('observation'))
                status = ('已通过' if reviewed and review_status == 'accepted'
                          else '有审查记录' if reviewed else '待复核')
                images.append(f'<figure><img src="{escape(src)}" alt="{escape(bid)} {label}">'
                              f'<figcaption>{escape(bid)} · {label} · {status}</figcaption></figure>')
                if reviewed:
                    notes.append(f'<p class="muted"><strong>{escape(bid)} 审核观察：</strong>'
                                 f'{escape(row["observation"])}</p>')
            if pose is None:
                pose = shot.get('start_state') if start == 0 else shot.get('split_states', {}).get(str(start))
            views = _span_views(shot, by_asset, start, scoped_frames)
            position = (shot.get('split_camera_positions', {}).get(str(start)) or shot.get('camera_position'))
            cam = ' · '.join(value for value in (shot.get('shot_size'), position,
                                                  shot.get('primary_camera_motion')) if value)
            boards = '、'.join(board['board_id'] for board, _ in linked) or '未登记'
            content = ''.join(images) or '<div class="placeholder">计划未绑定板图</div>'
            cards.append(
                f'<div class="card shot-card span-card" data-span-id="{escape(span_id)}" '
                f'data-source-start-ms="{start}" data-source-end-ms="{end}">'
                f'<div class="shot-media">{content}</div><div class="shot-body">'
                f'<div class="card-head"><strong>{escape(sid)} · {escape(span_id)}</strong>'
                f'<span class="muted">镜内 {_sec(start)}–{_sec(end)}</span></div>'
                f'<p class="muted">{escape(vid)} / {escape(boards)} · {escape(cam)}</p>'
                f'<p><strong>此切点起态：</strong>{escape(pose or "未登记")}</p>'
                f'<p class="muted"><strong>计划可见视图：</strong>{escape(views)}</p>'
                + ''.join(notes) + '</div></div>'
            )
    return cards


def render_preview(run, out=None, *, image_overrides=None):
    """Build a static HTML visual board of all current artifacts and images in a run."""
    from . import engine
    run_path = Path(run).resolve()
    state = read(run_path / 'checkpoint.json')
    engine.integrity(run_path, state)
    workflow = engine.standard(run_path, state)
    brief = _load_artifact(run_path, state, 'brief') or {}
    route = _load_artifact(run_path, state, 'route') or {}
    story = _load_artifact(run_path, state, 'story')
    style = _load_artifact(run_path, state, 'style')
    storyboard = _load_artifact(run_path, state, 'storyboard')
    assets = _load_artifact(run_path, state, 'assets')
    edit_sound = _load_artifact(run_path, state, 'edit_sound')
    asset_media = _load_artifact(run_path, state, 'asset_media')
    board_media = _load_artifact(run_path, state, 'board_media')
    plan = _load_artifact(run_path, state, 'production_plan')
    video_prompts = _load_artifact(run_path, state, 'video_prompts')

    dest = Path(out).resolve() if out else (run_path / 'preview' / 'review_board.html')
    dest.parent.mkdir(parents=True, exist_ok=True)

    overrides = image_overrides or {}

    def resolve_img(key, media):
        if key in overrides and Path(overrides[key]).is_file():
            return _rel_src(dest.parent, Path(overrides[key]))
        if media and (run_path / media['file']).is_file():
            return _rel_src(dest.parent, run_path / media['file'])
        return None

    # Index accepted media AND in-progress fanout media results so partial runs preview nicely too.
    asset_imgs = {}
    if asset_media:
        for row in asset_media.get('items', []):
            asset_imgs[row.get('reference_key', row['item'])] = row
    else:
        for key, row in state['stages'].get('asset_media', {}).get('results', {}).items():
            asset_imgs[key] = row

    board_imgs = {}
    if board_media:
        for row in board_media.get('items', []):
            board_imgs[row.get('board_id', row['item'])] = row
    else:
        for key, row in state['stages'].get('board_media', {}).get('results', {}).items():
            board_imgs[key] = row

    shot_to_board = {}
    if plan:
        span_to_shot = {
            sp['span_id']: sp['shot_id']
            for seg in plan.get('segments', [])
            for sp in seg.get('source_spans', [])
        }
        for board in plan.get('boards', []):
            for panel in board.get('panels', []):
                sid = panel.get('shot_id') or span_to_shot.get(panel.get('span_id'))
                if sid and board['board_id'] not in shot_to_board.get(sid, []):
                    shot_to_board.setdefault(sid, []).append(board['board_id'])

    sections = []
    if plan and storyboard and 'production.json' in state.get('standard_hashes', {}):
        from . import quad
        production = read(run_path / 'standard' / 'production.json')['production']
        if production.get('segment_layout') == quad.LAYOUT:
            images = {b['panels'][0]['span_id']: resolve_img(b['board_id'], board_imgs.get(b['board_id']))
                      for b in plan['boards']}
            rows = {s['id']: s for s in storyboard['items']}
            sheets = quad.cards(plan['segments'], rows, images)
            sections.append(f'<section><style>{quad.CSS}</style><h2>四宫格 · 每段提交一次</h2>'
                            f'<p>每格展示该组第一镜的起态。下方保留全部首帧，画面依次全屏播放。</p>{sheets}</section>')

    # 1. Stage pipeline overview
    stage_cards = []
    for row in workflow['stages']:
        sid = row['id']
        st = state['stages'][sid]['status']
        stage_cards.append(f'<div class="stage-pill"><span>{escape(sid)}</span>{_badge(st)}</div>')
    sections.append(f'<section><h2>流程进度（{len(workflow["stages"])} 阶段）</h2><div class="stage-grid">{"".join(stage_cards)}</div></section>')

    # 2. Story
    if story:
        cards = []
        for sc in story.get('items', []):
            dur = _sec(sc['duration_ms']) if 'duration_ms' in sc else f"{sc.get('duration_seconds', '')}s"
            meta = ' · '.join(x for x in [sc.get('location'), sc.get('time'), dur] if x)
            chars = '、'.join(sc.get('characters', []))
            dialogues = ''.join(
                f'<li><strong>{escape(d["speaker_id"])}</strong>：{escape(d["text"])}'
                + (f' <em>（{escape(d["delivery_note"])}）</em>' if d.get('delivery_note') else '') + '</li>'
                for d in sc.get('dialogue', [])
            )
            narr = f'<p class="muted">旁白：{escape(sc["narration"])}</p>' if sc.get('narration') else ''
            cards.append(
                f'<div class="card"><div class="card-head"><strong>{escape(sc["id"])}</strong><span class="muted">{escape(meta)}</span></div>'
                + (f'<div class="muted">角色：{escape(chars)}</div>' if chars else '')
                + f'<p><strong>场次目标：</strong>{escape(sc.get("scene_goal", ""))}</p>'
                + f'<p>{escape(sc.get("action", ""))}</p>'
                + (f'<ul class="dialogue">{dialogues}</ul>' if dialogues else '')
                + narr + '</div>'
            )
        sections.append(f'<section><h2>剧本（{len(story.get("items", []))} 场）</h2><div class="cards">{"".join(cards)}</div></section>')

    # 3. Style
    if style:
        rows_html = ''.join(
            f'<tr><td><code>{escape(it["id"])}</code></td><td>{escape(it.get("axis", ""))}</td>'
            f'<td>{escape(it.get("rule", ""))}</td><td class="muted">{escape(it.get("story_reason", ""))}</td></tr>'
            for it in style.get('items', [])
        )
        sections.append(f'<section><h2>视觉风格与规则</h2><table><thead><tr><th>ID</th><th>维度</th><th>规则</th><th>动机</th></tr></thead><tbody>{rows_html}</tbody></table></section>')

    # 4. Assets & Asset Media
    if assets or asset_imgs:
        cards = []
        shown_keys = set()
        for asset in (assets or {}).get('items', []):
            reqs = asset.get('media_requirements', [])
            img_blocks = []
            for req in reqs:
                key = req['reference_key']
                shown_keys.add(key)
                media = asset_imgs.get(key)
                src = resolve_img(key, media)
                if src:
                    img_blocks.append(
                        f'<figure><img src="{escape(src)}" alt="{escape(key)}"><figcaption>{escape(key)} ({media.get("width", "?")}×{media.get("height", "?")})</figcaption></figure>'
                    )
                else:
                    img_blocks.append(f'<div class="placeholder">待出图：{escape(key)}</div>')
            if not reqs and asset['id'] in asset_imgs:
                media = asset_imgs[asset['id']]
                shown_keys.add(asset['id'])
                src = resolve_img(asset['id'], media)
                if src:
                    img_blocks.append(f'<figure><img src="{escape(src)}" alt="{escape(asset["id"])}"><figcaption>{escape(asset["id"])}</figcaption></figure>')
            title = asset.get('display_name') or asset['id']
            inv = '；'.join(asset.get('invariant_features', []))
            cards.append(
                f'<div class="card"><div class="card-head"><strong>{escape(title)}</strong><span class="chip">{escape(asset.get("kind", ""))}</span></div>'
                f'<p>{escape(asset.get("description", ""))}</p>'
                + (f'<p class="muted"><strong>锁定特征：</strong>{escape(inv)}</p>' if inv else '')
                + f'<p class="muted"><strong>连续性：</strong>{escape(asset.get("continuity_rules", ""))}</p>'
                + f'<div class="thumb-row">{"".join(img_blocks)}</div></div>'
            )
        sections.append(f'<section><h2>资产设定与参考图（{len(asset_imgs)} 张已出图）</h2><div class="cards two-col">{"".join(cards)}</div></section>')

    # 5. Storyboard & First Frames
    span_cards = []
    if storyboard and plan and any(seg.get('source_spans') for seg in plan.get('segments', [])):
        config = (read(run_path / 'standard' / 'production.json')['production']
                  if 'production.json' in state.get('standard_hashes', {}) else {})
        review = _load_artifact(run_path, state, 'board_media_review') or {}
        observations = {row['target_id']: row for row in review.get('observations', [])}
        span_cards = _span_cards(
            plan, storyboard, assets or {}, board_imgs, observations, resolve_img, scoped(config),
            item_states=state['stages'].get('board_media', {}).get('item_states', {}),
            review_status=state['stages'].get('board_media_review', {}).get('status'),
        )
    if span_cards:
        sections.append(f'<section><h2>分镜与逐镜首帧（{len(span_cards)} 个切片）</h2>'
                        f'<div class="cards">{"".join(span_cards)}</div></section>')
    elif storyboard:
        cards = []
        sound_by_shot = {x['shot_id']: x for x in (edit_sound or {}).get('items', [])}
        for sh in storyboard.get('items', []):
            sid = sh['id']
            dur = _sec(sh['duration_ms']) if 'duration_ms' in sh else f"{sh.get('duration_seconds', '')}s"
            bids = shot_to_board.get(sid, [f'BOARD-{sh.get("scene_id", "")}'])
            imgs = []
            for bid in bids:
                media = board_imgs.get(bid)
                src = resolve_img(bid, media)
                if src:
                    imgs.append(f'<figure><img src="{escape(src)}" alt="{escape(bid)}"><figcaption>{escape(bid)} ({media.get("width", "?")}×{media.get("height", "?")})</figcaption></figure>')
            img_html = ''.join(imgs) or '<div class="placeholder">首帧待生成</div>'
            cam = ' · '.join(x for x in [sh.get('shot_size'), sh.get('camera_position'), sh.get('primary_camera_motion')] if x)
            ed = sound_by_shot.get(sid, {})
            cards.append(
                f'<div class="card shot-card"><div class="shot-media">{img_html}</div><div class="shot-body">'
                f'<div class="card-head"><strong>{escape(sid)} ({escape(sh.get("scene_id", ""))})</strong><span class="muted">{escape(dur)} · {escape(cam)}</span></div>'
                f'<p><strong>动作：</strong>{escape(sh.get("action", ""))}</p>'
                f'<p class="muted"><strong>起态：</strong>{escape(sh.get("start_state", ""))} → <strong>终态：</strong>{escape(sh.get("end_state", ""))}</p>'
                f'<p class="muted"><strong>声音：</strong>{escape(ed.get("sound") or sh.get("sound", ""))} | <strong>切点：</strong>{escape(sh.get("cut_motivation", ""))}</p>'
                '</div></div>'
            )
        sections.append(f'<section><h2>分镜与逐镜首帧（{len(storyboard.get("items", []))} 镜 / {len(board_imgs)} 张首帧）</h2><div class="cards">{"".join(cards)}</div></section>')

    # 6. Video Prompts
    if video_prompts:
        cards = []
        for vp in video_prompts.get('items', []):
            vid = vp.get('video_id') or vp.get('item', '')
            dur = _sec(vp['duration_ms']) if 'duration_ms' in vp else ''
            text_body = vp.get('prompt', '')
            cards.append(
                f'<div class="card"><div class="card-head"><strong>{escape(vid)}</strong><span class="muted">{escape(dur)} · {escape(vp.get("mode", ""))}</span></div>'
                f'<pre class="prompt-box">{escape(text_body)}</pre></div>'
            )
        sections.append(f'<section><h2>视频片段提示词（{len(video_prompts.get("items", []))} 段）</h2><div class="cards">{"".join(cards)}</div></section>')

    # 7. Reviews summary
    review_cards = []
    for row in workflow['stages']:
        if not row.get('reviews'):
            continue
        rev = _load_artifact(run_path, state, row['id'])
        if not rev:
            continue
        issues_html = ''.join(
            f'<li><span class="sev">{escape(it["severity"])}</span> <strong>{escape(it.get("location", ""))}</strong>：{escape(it.get("reason", ""))}</li>'
            for it in rev.get('issues', [])
        ) or '<li class="muted">无缺陷问题</li>'
        scores = ' · '.join(f'{c["name"]}:{c["score"]}/4' for c in rev.get('criteria', []))
        review_cards.append(
            f'<div class="card"><div class="card-head"><strong>{escape(row["id"])}</strong>{_badge(rev.get("verdict", ""))}</div>'
            f'<div class="muted">{escape(scores)}</div><ul>{issues_html}</ul></div>'
        )
    if review_cards:
        sections.append(f'<section><h2>独立评审记录</h2><div class="cards two-col">{"".join(review_cards)}</div></section>')

    title = brief.get('title', run_path.name)
    meta_line = ' · '.join(x for x in [
        f"风格: {brief.get('style', '-')}",
        f"画幅: {brief.get('distribution', '-')}",
        f"时长: {brief.get('duration_seconds', '-')}s",
        f"编剧路由: {route.get('writer', '-')} ({route.get('capability_tier', 'specialized')})",
        f"Run: {state.get('run_id', '')[:12]}",
    ])
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{escape(title)} — Video Flow 审片看板</title>
<style>
  :root {{ --bg:#0f172a; --panel:#1e293b; --border:#334155; --text:#f1f5f9; --muted:#94a3b8; --accent:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:28px; background:var(--bg); color:var(--text); font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; }}
  header {{ max-width:1360px; margin:0 auto 24px; padding:20px 24px; background:var(--panel); border:1px solid var(--border); border-radius:12px; }}
  header h1 {{ margin:0 0 6px; font-size:22px; }}
  main {{ max-width:1360px; margin:0 auto; display:flex; flex-direction:column; gap:24px; }}
  section h2 {{ margin:0 0 12px; font-size:17px; color:var(--accent); }}
  .stage-grid {{ display:flex; flex-wrap:wrap; gap:8px; }}
  .stage-pill {{ display:flex; align-items:center; gap:8px; padding:6px 10px; background:var(--panel); border:1px solid var(--border); border-radius:8px; font-size:12px; }}
  .badge {{ padding:2px 8px; border-radius:999px; color:#fff; font-size:11px; font-weight:600; }}
  .chip {{ padding:2px 8px; border-radius:6px; background:#0ea5e933; color:var(--accent); font-size:12px; }}
  .cards {{ display:flex; flex-direction:column; gap:12px; }}
  .cards.two-col {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(420px,1fr)); gap:12px; }}
  .card {{ background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:8px; }}
  .muted {{ color:var(--muted); font-size:13px; }}
  .thumb-row {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:10px; }}
  figure {{ margin:0; background:#0b1220; border:1px solid var(--border); border-radius:8px; padding:6px; max-width:260px; }}
  figure img {{ display:block; max-width:100%; max-height:220px; border-radius:4px; object-fit:contain; }}
  figcaption {{ font-size:11px; color:var(--muted); margin-top:4px; word-break:break-all; }}
  .placeholder {{ padding:14px; border:1px dashed var(--border); border-radius:8px; color:var(--muted); font-size:12px; text-align:center; }}
  .shot-card {{ display:grid; grid-template-columns:280px 1fr; gap:16px; align-items:start; }}
  @media (max-width:760px) {{ .shot-card {{ grid-template-columns:1fr; }} }}
  table {{ width:100%; border-collapse:collapse; background:var(--panel); border-radius:10px; overflow:hidden; }}
  th,td {{ padding:10px 12px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ background:#0b1220; color:var(--muted); font-weight:600; }}
  .prompt-box {{ margin:0; padding:12px; background:#0b1220; border:1px solid var(--border); border-radius:8px; white-space:pre-wrap; word-break:break-word; font:13px/1.6 Consolas,monospace; color:#e2e8f0; }}
  .dialogue {{ margin:6px 0 0; padding-left:18px; }}
  .sev {{ display:inline-block; padding:1px 6px; border-radius:4px; background:#dc262633; color:#f87171; font-weight:600; font-size:12px; }}
</style>
</head>
<body>
<header>
  <h1>{escape(title)} — Video Flow 审片看板</h1>
  <div class="muted">{escape(meta_line)}</div>
</header>
<main>{"".join(sections)}</main>
</body>
</html>
"""
    dest.write_text(html, encoding='utf-8')
    return {'status': 'ok', 'preview_html': str(dest), 'run': str(run_path),
            'stages_total': len(workflow['stages']),
            'asset_images': len(asset_imgs), 'board_images': len(board_imgs)}
