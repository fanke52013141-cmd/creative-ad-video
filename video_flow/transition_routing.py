"""Map approved shot boundaries to exactly one generation or editing destination."""
from __future__ import annotations

from .contracts import require, text

PROTOCOL = 'edge_v1'
HANDOFF_PATH = '剪辑交接.txt'
HANDOFF_ROLE = 'transition_handoff'
POST_METHODS = frozenset({'roll_match', 'reflection_match', 'dissolve', 'fade'})
METHOD_NAMES = {
    'straight_cut': '直切', 'action_match': '动作匹配切', 'eyeline_match': '视线匹配切',
    'graphic_match': '构图匹配切', 'occlusion_cut': '前景遮挡隐切', 'whip_match': '甩镜接切',
    'roll_match': '滚转接切', 'reflection_match': '倒影接切', 'dissolve': '叠化', 'fade': '淡出淡入',
}


def needs_post(edge):
    return edge['method'] in POST_METHODS or edge.get('audio_bridge') in {'j_cut', 'l_cut'}


def _safe_cue(value):
    require(text(value) and not any(c in value for c in '\n\r【】@＠{}'),
            'transition cue must be inline text without reference tokens')
    return value.strip().rstrip('。')


def outgoing_text(edge):
    return (f"出镜：{_safe_cue(edge['exit_cue'])}。"
            f"切点：{_safe_cue(edge['cut_cue'])}，{METHOD_NAMES[edge['method']]}。")


def incoming_text(edge):
    return f"接镜：{_safe_cue(edge['entry_cue'])}。"


def route_edges(edges, segments):
    """Use the final span of A and the first span of B; ignore synthetic holds."""
    require(isinstance(edges, list), 'transition_edges must be a list')
    spans = []
    for segment in segments:
        rows = {row['span_id']: row for row in segment['timeline'] if 'span_id' in row}
        for span in segment['source_spans']:
            spans.append((span, segment['video_id'], rows[span['span_id']]))
    boundaries = [(a, b) for a, b in zip(spans, spans[1:]) if a[0]['shot_id'] != b[0]['shot_id']]
    require(len(edges) == len(boundaries), 'transition edges must cover every adjacent source shot boundary')
    routes = []
    seen = set()
    for edge, (a, b) in zip(edges, boundaries):
        require(isinstance(edge, dict), 'transition edge must be an object')
        require(text(edge.get('id')) and edge['id'] not in seen, 'transition edge id must be unique')
        seen.add(edge['id'])
        require((edge.get('from_shot_id'), edge.get('to_shot_id')) == (a[0]['shot_id'], b[0]['shot_id']),
                'transition endpoints differ from adjacent source shots')
        require(edge.get('method') in METHOD_NAMES, 'unsupported transition method')
        outgoing_text(edge)
        incoming_text(edge)
        audio = edge.get('audio_bridge', 'none')
        require(audio in {'none', 'j_cut', 'l_cut'}, 'unsupported transition audio bridge')
        if audio != 'none':
            _safe_cue(edge.get('audio_cue'))
        else:
            require(not edge.get('audio_cue'), 'audio cue without an audio bridge')
        post = a[1] != b[1]
        require(post or not needs_post(edge), 'post-produced transition crosses a generation boundary')
        routes.append({'edge': edge, 'execution': 'post' if post else 'generation',
                       'from_video_id': a[1], 'to_video_id': b[1],
                       'from_span_id': a[0]['span_id'], 'to_span_id': b[0]['span_id'],
                       'from_local_ms': a[2]['local_end_ms'], 'to_local_ms': b[2]['local_start_ms']})
    return routes


def in_segment(routes, video_id):
    return [r['edge'] for r in routes if r['execution'] == 'generation' and r['from_video_id'] == video_id]


def handoff_text(routes):
    post = [route for route in routes if route['execution'] == 'post']
    if not post:
        return None
    lines = ['跨生成段剪辑交接', '时码是各生成片段内的毫秒数，不是成片时间。只剪一次；剔除平台最低时长的补时。']
    for r in post:
        e = r['edge']
        lines += ['', f"{e['from_shot_id']} → {e['to_shot_id']}｜{METHOD_NAMES[e['method']]}",
                  f"出点：{r['from_video_id']} / {r['from_span_id']} / {r['from_local_ms']} ms；{_safe_cue(e['exit_cue'])}",
                  f"入点：{r['to_video_id']} / {r['to_span_id']} / {r['to_local_ms']} ms；{_safe_cue(e['entry_cue'])}",
                  f"剪接条件：{_safe_cue(e['cut_cue'])}"]
        if e['method'] in {'dissolve', 'fade'}:
            lines.append('剪前检查两端可用余量；补时静帧不当作衔接余量。没有足够余量就先补素材，或经导演确认改为直切。')
        if e['method'] in {'occlusion_cut', 'whip_match', 'roll_match', 'reflection_match'}:
            lines.append('保持正式首帧清晰；精确对齐的遮罩、模糊、滚转或倒影交给后期。')
        if e.get('audio_bridge') in {'j_cut', 'l_cut'}:
            label = 'J-cut（下镜声音提前）' if e['audio_bridge'] == 'j_cut' else 'L-cut（上镜声音延续）'
            lines.append(f"声音：{label}；{_safe_cue(e['audio_cue'])}")
    return '\n'.join(lines) + '\n'


def post_handles(routes, video_id):
    """Only own side, not neighboring shot's description or its audio plan."""
    handles = []
    for r in routes:
        if r['execution'] != 'post':
            continue
        e = r['edge']
        if r['from_video_id'] == video_id:
            handles.append({'span_id': r['from_span_id'], 'side': 'out', 'cue': e['exit_cue']})
        if r['to_video_id'] == video_id:
            handles.append({'span_id': r['to_span_id'], 'side': 'in', 'cue': e['entry_cue']})
    return handles


def row_parts(segment, span_id):
    spans = segment['source_spans']
    i = next(i for i, span in enumerate(spans) if span['span_id'] == span_id)
    edges = {(e['from_shot_id'], e['to_shot_id']): e for e in segment['transition_edges']}
    outgoing = edges.get((spans[i]['shot_id'], spans[i+1]['shot_id'])) if i+1 < len(spans) else None
    incoming = edges.get((spans[i-1]['shot_id'], spans[i]['shot_id'])) if i else None
    handles = {h['side']: _safe_cue(h['cue']) for h in segment['transition_handles'] if h['span_id'] == span_id}
    prefix = incoming_text(incoming) if incoming else f"开场承接：{handles['in']}。" if 'in' in handles else ''
    ending = outgoing_text(outgoing) if outgoing else f"收尾动作：{handles['out']}。" if 'out' in handles else ''
    return prefix, ending, (outgoing_text(outgoing) if outgoing else None)
