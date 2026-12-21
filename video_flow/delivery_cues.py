"""Route reviewed dialogue and critical sound independently of voice files."""
from __future__ import annotations

from .contracts import require, text

PROTOCOL = 'locked_cues_v1'
FIELD = 'delivery_evidence_protocol'
SOURCE_PATH = '_校验/approved_cues.json'
SOURCE_ROLE = 'approved_delivery_cues'
POST_PATH = '声音后期交接.txt'
POST_ROLE = 'approved_post_sound'
SOUND_TAG = '同期声音：'


def enabled(config):
    return config.get(FIELD) == PROTOCOL


def _rows(value, label):
    require(isinstance(value, list) and all(isinstance(x, dict) for x in value),
            f'invalid {label} rows')
    return value


def snapshot(story, edit):
    return {
        'scenes': [{'scene_id': row['id'], 'dialogue': [
            {k: cue[k] for k in ('speaker_id', 'text')}
            for cue in row['dialogue']]} for row in story['items']],
        'edits': [{k: row[k] for k in ('shot_id', 'dialogue_cues', 'sound_cues') if k in row}
                  for row in edit['items']],
    }


def locked_cues(source, shots, segments=None):
    """Validate source ordinals first, then resolve to the approved spans."""
    require(isinstance(source, dict) and set(source) == {'scenes', 'edits'},
            'invalid locked cue source')
    index = {r.get('shot_id', r.get('id')): r for r in shots}
    scenes, expected = set(), {}
    for scene in _rows(source['scenes'], 'scene'):
        sid = scene.get('scene_id')
        require(text(sid) and sid not in scenes, 'invalid or duplicate dialogue scene')
        scenes.add(sid)
        for n, cue in enumerate(_rows(scene.get('dialogue'), 'dialogue'), 1):
            require(set(cue) == {'speaker_id', 'text'} and all(text(v) for v in cue.values())
                    and not any('\n' in v or '\r' in v for v in cue.values()), 'invalid approved dialogue')
            expected[(sid, n)] = cue
    require({r['scene_id'] for r in shots} == scenes, 'locked cue scenes differ from shots')
    edits, covered, cues = set(), set(), []
    for entry in _rows(source['edits'], 'edit'):
        shot_id = entry.get('shot_id')
        require(text(shot_id) and shot_id in index and shot_id not in edits,
                f'invalid or duplicate edit_sound shot: {shot_id}')
        edits.add(shot_id)
        shot = index[shot_id]
        for kind, key in [('dialogue', 'dialogue_cues'), ('sound', 'sound_cues')]:
            for n, row in enumerate(_rows(entry.get(key, []), key), 1):
                t = row.get('source_time_ms')
                require('source_time_ms' not in row or (type(t) is int and 0 <= t < shot['duration_ms']),
                        f'invalid cue source_time_ms: {shot_id}/{key}/{n}')
                cue = {'type': kind, 'shot_id': shot_id, 'source_time_ms': t}
                if kind == 'dialogue':
                    pos = row.get('dialogue_index')
                    ident = (shot['scene_id'], pos) if type(pos) is int else None
                    require(set(row) <= {'dialogue_index', 'source_time_ms'} and ident in expected and ident not in covered,
                            f'dialogue cue needs one unique approved scene dialogue index: {shot_id}/{n}')
                    covered.add(ident)
                    cue.update(expected[ident], cue_id=f'D:{ident[0]}:{pos}', delivery='native')
                else:
                    line, dest = row.get('text'), row.get('delivery')
                    require(set(row) <= {'text', 'delivery', 'source_time_ms'} and text(line)
                            and not any(v in line for v in ('\n', '\r', '【', '】', '@', '＠', SOUND_TAG))
                            and dest in ('native', 'post') and (dest != 'post' or t is not None),
                            f'invalid approved sound cue: {shot_id}/{n}')
                    cue.update(cue_id=f'A:{shot_id}:{n}', text=line, delivery=dest)
                cues.append(cue)
    require(edits == set(index), 'locked edit rows do not cover all source shots')
    require(covered == set(expected), 'needs_input: approved dialogue missing explicit edit_sound shot mapping: ' +
            ', '.join(f'{s}/{i}' for s, i in sorted(set(expected) - covered)))
    if segments is None:
        return cues
    by_shot = {}
    for segment in segments:
        times = {r['span_id']: r['local_start_ms'] for r in segment['timeline'] if 'span_id' in r}
        for span in segment['source_spans']:
            by_shot.setdefault(span['shot_id'], []).append((segment['video_id'], span, times[span['span_id']]))
    for cue in cues:
        t = cue['source_time_ms']
        choices = [p for p in by_shot.get(cue['shot_id'], []) if t is None or
                   p[1]['source_start_ms'] <= t < p[1]['source_end_ms']]
        require(len(choices) == 1, f'needs_input: {cue["cue_id"]} requires a source_time_ms in one approved span')
        video, span, start = choices[0]
        cue.update(video_id=video, span_id=span['span_id'],
                   local_time_ms=None if t is None else start + t - span['source_start_ms'])
    return cues


def native_suffix(cues, span_id):
    rows = [row for row in cues if row['span_id'] == span_id
            and (row['type'], row['delivery']) == ('sound', 'native')]
    rows.sort(key=lambda row: (row.get('local_time_ms') is None, row.get('local_time_ms') or 0))
    sounds = [(f"段内 {row['local_time_ms']/1000:g} 秒，" if row.get('local_time_ms') is not None else '')
              + row['text'] for row in rows]
    if not sounds:
        return ''
    value = f'；{SOUND_TAG}' + '；'.join(sounds)
    return value if value.endswith(('。', '！', '？', '…')) else value + '。'


def check_prompt(prompt, segment, cues):
    """Verify exact quoted speech and native sound in actual segment text."""
    from .voice_handoff import check_attributed_cues
    _, sep, body = prompt.partition('\n\n')
    lines = body.splitlines()
    require(sep and len(lines) == len(segment['timeline']), 'invalid locked cue timeline')
    dialogue_body = []
    for line, row in zip(lines, segment['timeline']):
        sid = row.get('span_id')
        if sid is None:
            require(SOUND_TAG not in line, 'approved sounds cannot appear in padding')
            dialogue_body.append(line)
            continue
        cap, sep, action = line.partition('】')
        require(sep, 'locked cue timeline row lacks caption')
        if 'transition_edges' in segment:
            from .transition_routing import row_parts
            prefix, ending, _ = row_parts(segment, sid)
            require(action.startswith(prefix) and (not ending or action.endswith(ending)),
                    f'invalid approved transition around sound: {sid}')
            action = action[len(prefix):len(action)-len(ending) if ending else None]
        suffix = native_suffix(cues, sid)
        if suffix:
            require(action.count(suffix) == 1
                    and ('transition_edges' not in segment or action.endswith(suffix)),
                    f'approved native sound missing from prompt: {sid}')
            action = action.replace(suffix, '', 1)
        require(SOUND_TAG not in action, f'duplicate or unapproved native sound block: {sid}')
        require(all(c['text'] not in action for c in cues if c['span_id'] == sid and c['delivery'] == 'post'),
                f'post sound leaked into generation: {sid}')
        dialogue_body.append(cap + sep + action)
    check_attributed_cues('\n'.join(dialogue_body), segment,
                          [r for r in cues if r['type'] == 'dialogue'])


def post_text(cues):
    cues = sorted((r for r in cues if r['delivery'] == 'post'),
                  key=lambda r: (r['video_id'], r['local_time_ms'], r['cue_id']))
    if not cues:
        return ''
    return '后期声音交接（不写入生成提示词）\n' + '\n'.join(
        f'{r["cue_id"]}｜{r["video_id"]}/{r["span_id"]}｜段内 {r["local_time_ms"]/1000:g} 秒｜{r["text"]}'
        for r in cues)
