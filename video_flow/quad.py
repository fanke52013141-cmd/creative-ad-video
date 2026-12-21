"""Opt-in request grouping and a derived four-cell view. No image generation."""
from __future__ import annotations

from html import escape
from urllib.parse import quote

from .contracts import require, text

LAYOUT = 'quad_v1'
PATH = '四宫格分段.html'
ROLE = 'segment_overview'
MAX_MS = 30000
FIELDS = ('generation_group', 'generation_mode', 'force_independent',
          'independent_reason', 'quad_anchor')


def check_shots(shots):
    for shot in shots:
        sid = shot.get('shot_id', shot.get('id'))
        mode = shot.get('generation_mode', 'adaptive')
        require(mode in ('adaptive', 'continuous_take', 'independent') and
                type(shot.get('force_independent', False)) is bool, f'{sid}: invalid generation mode')
        if mode == 'independent' or shot.get('force_independent'):
            require(text(shot.get('independent_reason')), f'{sid}: independent_reason required')
        if 'generation_group' in shot:
            require(text(shot['generation_group']), f'{sid}: empty generation_group')
        require(type(shot.get('quad_anchor', False)) is bool, f'{sid}: invalid quad_anchor')


def can_join(left, right, edges):
    """Both sides must opt in to a cross-scene cut. Never invent a cut."""
    group = left.get('generation_group')
    if group != right.get('generation_group'):
        return False
    if left['scene_id'] == right['scene_id']:
        return True
    return bool(group and (left['shot_id'], right['shot_id']) in edges)


def check_segment(segment, shots, edges):
    require(segment['generation_duration_ms'] <= MAX_MS, 'quad_v1 request exceeds 30 seconds')
    rows = [shots[span['shot_id']] for span in segment['source_spans']]
    if len(rows) > 1:
        require(all(r.get('generation_mode', 'adaptive') == 'adaptive'
                    and not r.get('force_independent') for r in rows),
                'quad_v1 cannot combine protected shots')
        require(all(can_join(a, b, edges) for a, b in zip(rows, rows[1:])),
                'quad_v1 needs a shared generation_group and approved cross-scene cut')
    require(sum(bool(r.get('quad_anchor')) for r in rows[1:]) <= 3,
            'quad_v1 has more than four anchors including the opening')


def cells(segment, shots):
    """Each cell covers consecutive spans, starting at an actual first frame."""
    spans = segment['source_spans']
    times = {t['span_id']: t for t in segment['timeline'] if 'span_id' in t}
    starts = [i for i, span in enumerate(spans) if not i or shots[span['shot_id']].get('quad_anchor')]
    require(len(starts) <= 4, 'too many quad anchors')
    # Fill unmarked cells at real cut points, farthest from existing anchors.
    while len(starts) < min(4, len(spans)):
        offsets = [times[s['span_id']]['local_start_ms'] for s in spans]
        ends = [offsets[j] for j in starts] + [times[spans[-1]['span_id']]['local_end_ms']]
        starts.append(max(range(len(spans)), key=lambda i: min(abs(offsets[i]-e) for e in ends)))
    starts.sort()
    return [spans[a:b] for a, b in zip(starts, starts[1:] + [len(spans)])]


def stamp(ms):
    minutes, rest = divmod(ms, 60000)
    return f'{minutes:02d}:{rest//1000:02d}' + (f'.{rest%1000:03d}'.rstrip('0') if rest % 1000 else '')


CSS = """
.q-sheet{max-width:1080px;margin:0 auto 38px;break-inside:avoid;font-variant-numeric:tabular-nums}
.q-sheet h3,.q-foot,.q-id{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:6px}
.q-sheet h3{font-size:18px;font-weight:550;margin:0 0 12px;letter-spacing:.02em}
.q-sheet small{font:13px/1.6 system-ui,sans-serif;opacity:.83}
.q-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 14px}
.q-cell{min-width:0;overflow-wrap:anywhere}
.q-cell img,.q-empty{display:block;width:100%;height:auto;background:#172b29;object-fit:contain}
.q-empty{aspect-ratio:16/9;display:grid;place-items:center;color:#aec7be;font-size:13px}
.q-id{padding:6px 0;font-size:13px}
.q-id b{font-weight:550}
.q-foot{padding:9px 0;border-top:1px solid #90a99c50;margin-top:10px;font-size:13px}
.q-sheet a{color:inherit;text-underline-offset:3px}
.q-sheet a:hover{color:#bc8c49}
@media(max-width:650px){.q-grid{gap:6px}.q-sheet h3{font-size:15px}.q-sheet small,.q-id,.q-foot{font-size:11px}}
@media print{.q-sheet{break-after:page;max-width:93vh}.q-sheet:last-child{break-after:auto}}
"""


def cards(segments, shots, images, *, directory=False):
    """Use local links; an unavailable frame is never substituted with a sibling."""
    out, cursor = [], 0
    for segment in segments:
        video = escape(segment['video_id'])
        times = {t['span_id']: t for t in segment['timeline'] if 'span_id' in t}
        length = sum(t['local_end_ms'] - t['local_start_ms'] for t in times.values())
        duration = segment['generation_duration_ms']
        spans = segment['source_spans']
        panels, links = [], []
        for i, block in enumerate(cells(segment, shots), 1):
            first, last = block[0]['span_id'], block[-1]['span_id']
            start, end = times[first]['local_start_ms'], times[last]['local_end_ms']
            label = ' · '.join(escape(s['shot_id']) for s in block)
            src = escape(images.get(first) or '', quote=True)
            picture = (f'<a href="{src}"><img loading="lazy" src="{src}" alt="{escape(block[0]["shot_id"])}"></a>'
                       if src else '<div class="q-empty">首帧待交</div>')
            panels.append(f'<div class="q-cell">{picture}<div class="q-id"><b>0{i}　{label}</b>'
                          f'<small>{stamp(start)} – {stamp(end)}</small></div></div>')
        panels += ['<div class="q-empty">空位 · 无新增镜头</div>'] * (4 - len(panels))
        for span in spans:
            label = escape(span['shot_id'])
            src = escape(images.get(span['span_id']) or '', quote=True)
            links.append(f'<a href="{src}">{label}</a>' if src else label + '（待交）')
        action = (f'<a href="./{quote(segment["prompt_path"])}">打开本段提示词 ↗</a>' if directory else '')
        pad = f' · 尾部弃用 {(duration-length)/1000:g} 秒' if length != duration else ''
        out.append(f'<article class="q-sheet"><h3><span>{video}　{stamp(cursor)} – {stamp(cursor+length)}</span>'
                   f'<small>{len(spans)} 镜 · 生成 {duration/1000:g} 秒{pad}</small></h3>'
                   f'<div class="q-grid">{"".join(panels)}</div>'
                   f'<div class="q-foot"><span>逐镜首帧　{"　".join(links)}</span>{action}</div></article>')
        cursor += length
    return ''.join(out)


def overview(manifest):
    """Reproducible, script-free HTML outside prompt/upload folders."""
    shots = {s['shot_id']: s for s in manifest['shots']}
    images = {b['panels'][0]['span_id']: './' + quote(b['path']) for b in manifest['boards']}
    body = cards(manifest['segments'], shots, images, directory=True)
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>四宫格分段</title><style>body{max-width:1080px;padding:3%;margin:auto;'
            'background:#f6f5ef;color:#173b35;font:15px/1.55 system-ui,sans-serif}'
            + CSS + '</style><body><h1>四宫格分段</h1>'
            '<p>每段提交一次。按左上、右上、左下、右下读图，格下为段内时间，每格展示所列首镜起态。'
            '按本段提示词绑定独立原图，成片全屏顺序播放，勿上传本页作为首帧。</p>'
            + body + '</body></html>\n')
