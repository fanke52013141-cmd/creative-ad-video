"""Explicit, fail-closed art-direction projections for newly locked dynamic runs."""
from .contracts import require, text


def scoped(production):
    return production.get('prompt_style') == 'dynamic' and production.get('frame_contract') == 'scoped_v1'


def declared_frame_times(shot):
    """Only t=0 and declared interior split points can begin an opening frame."""
    points = shot.get('split_points_ms', [])
    require(isinstance(points, list), f"{shot['id']}: invalid split_points_ms")
    return {0} | {ms for ms in points if type(ms) is int and 0 < ms < shot['duration_ms']}


def frame_camera_position(shot, time):
    """Use the approved continuation camera when it differs from t=0."""
    if time != 0:
        return shot.get('split_camera_positions', {}).get(str(time), shot['camera_position'])
    return shot['camera_position']


def frame_rules(storyboard, brief, style, shot_id=None, source_start_ms=0):
    """Validate explicit semantic scope; project just the identified opening frame."""
    plan = storyboard.get('frame_rule_scope', {})
    rules = {'brief': {str(i): rule for i, rule in enumerate(brief.get('constraints', []))},
             'style': {item['id']: item for item in style.get('items', [])}}
    shots = {s['id']: s for s in storyboard['items']}
    require(isinstance(plan, dict) and set(plan) <= set(rules), 'invalid frame_rule_scope')
    selected = {}
    for kind, source in rules.items():
        mapping = plan.get(kind, {})
        require(isinstance(mapping, dict) and mapping.keys() == source.keys(),
                f'needs_input: frame_rule_scope.{kind} must classify every approved rule exactly once')
        selected[kind] = []
        for key, rule in source.items():
            scope = mapping[key]
            location = f'frame_rule_scope.{kind}.{key}'
            if scope == 'all':
                include = True
            elif isinstance(scope, list):
                require(all(text(s) for s in scope) and len(set(scope)) == len(scope)
                        and set(scope) <= shots.keys(), f'{location}: unknown or duplicate shot ids')
                include = shot_id in scope
            elif isinstance(scope, dict):
                require(scope and scope.keys() <= shots.keys(), f'{location}: unknown or missing shot ids')
                for sid, times in scope.items():
                    require(isinstance(times, list) and times and all(type(ms) is int for ms in times)
                            and len(set(times)) == len(times) and set(times) <= declared_frame_times(shots[sid]),
                            f'{location}/{sid}: use 0 or declared split_points_ms, without duplicates')
                include = source_start_ms in scope.get(shot_id, ())
            else:
                require(False, f'{location}: choose all, [shot ids], {{shot id: [source start ms]}} or []')
            if include:
                selected[kind].append(rule)
    return selected


def binding_view(shot, binding, asset, time):
    """Return (visible, approved single view or None); no free-text interpretation."""
    identity = f"{shot['id']}/{binding['asset_id']}@{time}"
    available = {m['view'] for m in asset['media_requirements']
                 if m['required'] and m['state_id'] == binding['state_id']}
    require(available, f'{identity}: no approved view for asset state')
    risky = (binding.get('view_sensitive') or binding.get('first_frame_view') or
             binding.get('supplemental_view') or len(available) > 1)
    if time == 0:
        visible, view = binding['visible_in_first_frame'], binding.get('first_frame_view')
    else:
        entry = binding.get('split_visibility', {}).get(str(time))
        if entry is None:
            # A single approved reference may safely carry over only for a simple
            # object already present. A late entrant might still be off-camera.
            require(not risky and binding['visible_in_first_frame'],
                    f'needs_input: {identity} requires split_visibility at this cutpoint')
            visible, view = True, None
        else:
            visible, view = entry['visible'], entry.get('view')
    require(not view or visible, f'{identity}: hidden asset cannot name a visible view')
    if visible:
        require(not risky or view or (len(available) == 1 and not binding.get('view_sensitive')),
                f'needs_input: {identity} requires one explicit camera-visible view')
        require(not view or view in available, f'{identity}: unknown opening view {view}')
    return visible, view
