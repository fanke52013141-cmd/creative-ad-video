"""Carry authored edit intent between adjacent source shots, not generated file spans.

The new fields are optional for previously approved projects. They represent
editorial decisions, not proof that two rendered frames actually match.
"""
from .contracts import require, text
from .dynamic_prompts import no_authored_cut


METHODS = frozenset({
    'straight_cut', 'action_match', 'eyeline_match', 'graphic_match',
    'occlusion_cut', 'whip_match', 'roll_match', 'reflection_match', 'dissolve', 'fade',
})
AUDIO_BRIDGES = frozenset({'none', 'j_cut', 'l_cut'})
INTENT_FIELDS = frozenset({'id', 'from_scene_id', 'to_scene_id', 'purpose', 'bridge', 'reveal'})
EDGE_FIELDS = frozenset({'id', 'from_shot_id', 'to_shot_id', 'method',
                         'exit_cue', 'entry_cue', 'cut_cue'})
OPTIONAL_EDGE_FIELDS = frozenset({'intent_id', 'audio_bridge', 'audio_cue'})


def _fields(row, required, optional, path):
    require(isinstance(row, dict) and required <= row.keys() <= required | optional,
            f'{path}: missing or extra transition fields')
    for key, value in row.items():
        require(text(value) and value == value.strip() and value.splitlines() == [value],
                f'{path}.{key}: expected nonempty single-line text without outer whitespace')


def validate_story(story):
    """Validate the sparse program of significant beats; returns the same artifact."""
    if 'transition_intents' not in story:
        return story
    intents = story['transition_intents']
    require(isinstance(intents, list), 'story.transition_intents: expected array')
    scenes = {scene['id'] for scene in story['items']}
    seen = set()
    for i, intent in enumerate(intents):
        path = f'story.transition_intents[{i}]'
        _fields(intent, INTENT_FIELDS, frozenset(), path)
        require(intent['id'] not in seen, f'{path}.id: duplicate transition intent')
        require({intent['from_scene_id'], intent['to_scene_id']} <= scenes,
                f'{path}: unknown narrative scene')
        seen.add(intent['id'])
    return story


def validate_storyboard(storyboard, story, *, require_edges=False):
    """Check N−1 authored boundaries against ordered source shots and scene pairs.

    The caller can require the explicit edge protocol for a new locked workflow.
    A declared storyboard edge list or story intent list also enables
    the checks. A single source shot has no editorial boundary, even if split
    across generated videos or covered by a foreground object during the shot.
    """
    validate_story(story)
    intents = {intent['id']: intent for intent in story.get('transition_intents', [])}
    if not require_edges and 'transition_intents' not in story and 'transition_edges' not in storyboard:
        return storyboard
    edges = storyboard.get('transition_edges')
    require(isinstance(edges, list), 'storyboard.transition_edges: expected explicit edge array')
    shots = storyboard['items']
    require(len(edges) == len(shots) - 1,
            'storyboard.transition_edges: exactly one edge per adjacent source-shot pair')
    seen_ids, used_intents = set(), set()
    for i, (edge, left, right) in enumerate(zip(edges, shots, shots[1:])):
        path = f'storyboard.transition_edges[{i}]'
        _fields(edge, EDGE_FIELDS, OPTIONAL_EDGE_FIELDS, path)
        require(edge['id'] not in seen_ids, f'{path}.id: duplicate edge id')
        require((edge['from_shot_id'], edge['to_shot_id']) == (left['id'], right['id']),
                f'{path}: expected adjacent shots in storyboard order')
        require(left['id'] != right['id'], f'{path}: a source shot cannot transition to itself')
        require(edge['method'] in METHODS, f'{path}.method: unsupported cut method')
        require(all(no_authored_cut(edge[key]) for key in ('exit_cue', 'entry_cue', 'cut_cue')),
                f'{path}: describe actions and the trigger, not a second cut command')
        audio = edge.get('audio_bridge', 'none')
        require(audio in AUDIO_BRIDGES and ('audio_cue' in edge) == (audio != 'none'),
                f'{path}: J/L bridge requires its own cue; no bridge takes no cue')
        seen_ids.add(edge['id'])
        if 'intent_id' in edge:
            key = edge['intent_id']
            require(key in intents, f'{path}.intent_id: unknown story transition intent')
            require(key not in used_intents, f'{path}.intent_id: story intent already assigned')
            intent = intents[key]
            require((intent['from_scene_id'], intent['to_scene_id']) ==
                    (left['scene_id'], right['scene_id']), f'{path}: story intent scene pair mismatch')
            used_intents.add(key)
    require(used_intents == set(intents), 'storyboard.transition_edges: unassigned story transition intent')
    return storyboard
