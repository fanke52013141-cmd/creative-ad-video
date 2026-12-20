"""Validate and render user-supplied character voice references."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

from .contracts import FlowError, require

VOICE_DIRECTORY = '声音参考'
VOICE_EXTENSIONS = {'.mp3'}


def inspect_audio(path):
    """Decode audio metadata with ffprobe so a renamed text file cannot pass."""
    path = Path(path)
    require(path.is_file() and path.suffix.lower() in VOICE_EXTENSIONS,
            f'unsupported voice reference format: {path.name}')
    try:
        completed = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration,format_name',
             '-of', 'json', str(path)],
            check=True, capture_output=True, text=True,
        )
        details = json.loads(completed.stdout).get('format', {})
    except FileNotFoundError as exc:
        raise FlowError('ffprobe is required to verify voice references') from exc
    except (subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        raise FlowError(f'cannot decode voice reference: {path.name}') from exc
    names = {name.strip().lower() for name in details.get('format_name', '').split(',')}
    require('mp3' in names, f'voice reference is not MP3: {path.name}')
    try:
        duration_ms = round(float(details['duration']) * 1000)
    except (KeyError, TypeError, ValueError) as exc:
        raise FlowError(f'voice reference has no duration: {path.name}') from exc
    require(duration_ms > 0, f'voice reference has no playable duration: {path.name}')
    return {'format': 'mp3', 'duration_ms': duration_ms}


def _speaker_cue(cue, video_id):
    return video_id in cue.get('video_ids', [])


def speech_fragments(value):
    """Return exact quoted fragments when one cue is split across prose."""
    pieces = [value, *re.split(r'(?<=[。！？])|(?<=——)|(?<=…)', value)]
    return list(dict.fromkeys(
        piece.strip() for piece in pieces
        if piece.strip()
    ))


def render_voice_section(video_id, prompt, voices, cues, character_ids=None):
    """Prefix one V prompt with voice declarations and explicit speaker labels."""
    current = prompt
    marker = '素材声明：'
    if current.startswith('声音参考声明：') and marker in current:
        current = current[current.index(marker):]

    active = [cue for cue in cues if _speaker_cue(cue, video_id)]
    voice_by_id = {row['voice_id']: row for row in voices}
    selected_characters = set(character_ids or [])
    active_voice_ids = [
        voice['voice_id'] for voice in voices
        if voice.get('character_id') in selected_characters
    ]
    for cue in active:
        voice_id = cue.get('voice_id')
        if voice_id and voice_id not in active_voice_ids:
            active_voice_ids.append(voice_id)
    active_voice_ids = list(dict.fromkeys(active_voice_ids))
    active_by_speaker = {row['speaker_id']: row for row in voices}
    for cue in active:
        if cue.get('voice_id'):
            require(cue['voice_id'] in voice_by_id,
                    f'unknown voice binding: {video_id}/{cue["cue_id"]}')
            require(active_by_speaker[cue['speaker_id']]['voice_id'] == cue['voice_id'],
                    f'voice speaker mismatch: {video_id}/{cue["cue_id"]}')

    tags = {voice_id: index for index, voice_id in enumerate(active_voice_ids, 1)}
    lines = ['声音参考声明：']
    if active_voice_ids:
        reference_speakers = list(dict.fromkeys(
            voice_by_id[voice_id]['speaker_id'] for voice_id in active_voice_ids
        ))
        lines.append('本段声音参考角色：' + '、'.join(reference_speakers) + '。')
        for voice_id in active_voice_ids:
            row = voice_by_id[voice_id]
            lines.append(
                f'@声音{tags[voice_id]}：{row["canonical_name"]}.mp3；'
                f'绑定角色：{row["speaker_id"]}；用途：锁定音色、口音与说话方式，'
                '供后续配音或声音生成参考。'
            )
    elif active:
        lines.append('本段只有旁白或非六名角色声音，未绑定角色声音参考，后续单独选声。')
    else:
        lines.append('本段无角色对白，未绑定角色声音参考。')

    if active:
        speakers = list(dict.fromkeys(cue['speaker_id'] for cue in active))
        lines.append('本段对白说话人：' + '、'.join(speakers) + '。')
        lines.append('对白与说话人：')
        for cue in active:
            voice_id = cue.get('voice_id')
            voice_tag = f'@声音{tags[voice_id]}' if voice_id else '未提供角色声音参考'
            lines.append(
                f'{cue["cue_id"]}｜说话人：{cue["speaker_id"]}｜声音参考：{voice_tag}｜'
                f'“{cue["text"]}”'
            )
    elif active_voice_ids:
        lines.append('本段无角色对白，声音参考用于同屏角色的音色一致性。')

    for cue in active:
        speaker_label = f'[说话人：{cue["speaker_id"]}]'
        for fragment in sorted(speech_fragments(cue['text']), key=len, reverse=True):
            quoted = f'“{fragment}”'
            labelled = speaker_label + quoted
            current = current.replace(labelled, quoted)
            current = current.replace(quoted, labelled)

    return '\n'.join(lines + ['', current])


def check_attributed_cues(body, segment, cues):
    """Match each declared utterance once, in its source span, to an explicit
    named speaker. Never guess coreference; an ambiguous cue needs editing.
    """
    if not cues:
        return
    video_id = segment['video_id']
    # Parse timeline captions, not arbitrary mentions of "分镜2" in the action.
    pieces = re.split(r'^【[^｜】]+｜(?:分镜\d+|补时)｜?[^】]*】', body, flags=re.M)
    require(not pieces[0].strip() and len(pieces) == 1 + len(segment['timeline']),
            f'invalid dialogue timeline: {video_id}')
    by_span = {row['span_id']: section for row, section in zip(segment['timeline'], pieces[1:])
               if row.get('span_id')}
    used = set()
    for cue in cues:
        cue_id, speaker, spoken = cue['cue_id'], cue['speaker_id'], cue['text']
        span_id = cue.get('span_id')
        require(isinstance(span_id, str) and span_id in by_span, f'unknown dialogue span: {video_id}/{cue_id}')
        # Keep the spoken label human-readable. Use speaker_id="妈妈" and the
        # separate voice.character_id="CHAR001"; don't infer names from prose.
        clause = re.compile(r'(?:^|[。！？；，、：:！!?;”]|\s)' + re.escape(speaker)
                            + r'(?:(?:轻声|低声|小声|大声|高声|悄声|轻轻|低低地|压低声音|'
                              r'低头|笑着|接着|边走边|慢慢地|焦急地|温和地|平静地)){0,3}'
                              r'(?:回答(?:道)?|反问(?:道)?|追问(?:道)?|喊(?:道)?|答(?:道)?|'
                              r'问(?:道)?|说(?:道)?|念(?:道)?|旁白)?\s*[：:]?\s*“'
                            + re.escape(spoken) + '”')
        found = next((m for m in clause.finditer(by_span[span_id])
                      if (span_id, m.end()) not in used), None)
        require(found is not None, f'missing exact speaker/span/quote: {video_id}/{cue_id}')
        used.add((span_id, found.end()))


def render_dynamic_voices(prompt, segment_voice_refs, active_cues, *, scoped_segment=None):
    """Bind available voices once, preserving the director's inline dialogue."""
    header, sep, body = prompt.partition('\n\n')
    require(sep and header.startswith('分镜1') and '@声音' not in prompt,
            'expected unvoiced dynamic prompt')
    if scoped_segment is not None:
        check_attributed_cues(body, scoped_segment, active_cues)
    by_id = {v['voice_id']: v for v in segment_voice_refs}
    require(len(by_id) == len(segment_voice_refs), 'duplicate segment voice reference')
    names = []
    for i, voice in enumerate(segment_voice_refs, 1):
        speaker = voice['speaker_id']
        require(isinstance(speaker, str) and speaker.strip() and not re.search(r'[@＠\n\r]', speaker),
                'invalid voice speaker')
        names.append(f'{speaker}@声音{i}')
    for cue in active_cues:
        if cue.get('voice_id'):
            require(by_id.get(cue['voice_id'], {}).get('speaker_id') == cue['speaker_id'],
                    'dialogue voice mismatch')
        fragments = [s.strip() for s in re.split(r'(?<=[。！？])|(?<=——)|(?<=…)', cue['text']) if s.strip()]
        require(cue['text'] in body or (fragments and all(part in body for part in fragments)),
                f"missing inline dialogue: {cue['cue_id']}")
    if names:
        header += '\n' + '，'.join(names)
    return header + sep + body
