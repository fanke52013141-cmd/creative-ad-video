"""Invalidate consumed media identities without substring matching or stale work."""
from .contracts import require


def reset_stage(state, key):
    stage = state['stages'][key]
    task_ids = [stage.get('task_id')] + [c.get('task_id') for c in stage.get('item_states', {}).values()]
    for task_id in task_ids:
        if task_id:
            state['tasks'][task_id]['status'] = 'stale'
    if key in state['artifacts']:
        state['history'].append({'stage': key, **state['artifacts'].pop(key)})
    stage.update(status='pending', task_id=None)
    for field in ('approval', 'item_states', 'results', 'feedback', 'user_revision', 'item_revisions'):
        stage.pop(field, None)


def reopen_items(state, key, items):
    stage = state['stages'][key]
    require(set(items) <= set(stage['item_states']), 'unknown item in invalidation')
    for item in items:
        cell = stage['item_states'][item]
        if cell.get('task_id'):
            state['tasks'][cell['task_id']]['status'] = 'stale'
        stage['results'].pop(item, None)
        stage['item_states'][item] = dict(status='pending', attempts=cell['attempts'], task_id=None)
    if key in state['artifacts']:
        state['history'].append({'stage': key, **state['artifacts'].pop(key)})
    stage.update(status='in_progress', task_id=None)
    stage.pop('approval', None)


def affected_items(state, task_reader, stage, changed_keys, changed_inputs):
    result = []
    for item, cell in state['stages'][stage].get('item_states', {}).items():
        references = state['stages'][stage].get('results', {}).get(item, {}).get('consumed_refs')
        if cell.get('task_id') and (references is None or cell['status'] != 'done'):
            task = task_reader(cell['task_id'])
            if cell['status'] != 'done' and changed_inputs & task.get('input_refs', {}).keys():
                # A still-open task cannot submit against an old aggregate input revision.
                result.append(item)
                continue
            if references is None:
                references = task.get('fanout', {}).get('references')
        # Unknown consumption must never silently preserve stale output.
        if references is None or changed_keys & {ref['reference_key'] for ref in references}:
            result.append(item)
    return result


def invalidate_dependents(state, workflow, origin, changed_keys, task_reader, descendants):
    changed = set(changed_keys)
    dirty = {origin}
    affected = {}
    sliced_media = {'asset_media', 'board_media'}
    for row in workflow['stages']:
        key = row['id']
        if key == origin or key not in descendants:
            continue
        entry = state['stages'][key]
        changed_inputs = dirty & set(row['inputs'])
        if target := row.get('reviews'):
            active = entry['status'] in {'dispatched', 'running', 'needs_input', 'tool_blocked'}
            if target in dirty or (active and changed_inputs):
                # A completed review follows its reviewed output. An unrelated
                # aggregate revision alone must not orphan an accepted target.
                reset_stage(state, key)
                dirty.add(key)
            continue
        if not changed_inputs:
            continue
        if row.get('fanout') and 'item_states' in entry and changed_inputs <= sliced_media:
            items = affected_items(state, task_reader, key, changed, changed_inputs)
            if items:
                affected[key] = items
                reopen_items(state, key, items)
                dirty.add(key)
                changed.update(items)
        else:
            # The changed input is not a sliced media set (e.g. the
            # plan defining the queue); preserving items would be unsafe.
            if row.get('fanout') and entry.get('item_states'):
                affected[key] = list(entry['item_states'])
                changed.update(entry['item_states'])
            reset_stage(state, key)
            dirty.add(key)
    return affected
