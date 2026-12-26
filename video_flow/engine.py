"""Versioned task protocol and local acceptance engine.

Codex owns actual subagent spawning. dispatch produces a bounded task, bind records
the actual agent ID, and submit validates its receipt; no printed task is execution.
"""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import shutil
import uuid
import yaml
from .contracts import (FlowError, require, brief_check, artifact_check, review_check, review_v1_check, validate_item_feedback, text,
                        media_item_check, media_check, fanout_set_check, video_prompt_check)
from .storage import read, write, digest, tree_digest, inside, transaction

ROOT = Path(__file__).resolve().parents[1]
GENESIS = 'GENESIS'
REVIEW_V1 = 'item-evidence-v1'


def current_protocol(workflow):
    return workflow.get('review_protocol') == REVIEW_V1


def event_digest(ev):
    body = {k: v for k, v in ev.items() if k != 'digest'}
    payload = json.dumps(body, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def event(state, action, **fields):
    prev = state['events'][-1]['digest'] if state['events'] and 'digest' in state['events'][-1] else GENESIS
    ev = {'time': datetime.now(timezone.utc).isoformat(), 'action': action, 'seq': len(state['events']), 'prev': prev, **fields}
    ev['digest'] = event_digest(ev)
    state['events'].append(ev)


def verify_events(state):
    """Hash-chained history: any edit or reordering of persisted events breaks the chain.

    Runs created before chaining have unchained prefixes; they verify only until the
    first chained event, after which chaining is mandatory.
    """
    prev = GENESIS
    chained = False
    for i, ev in enumerate(state['events']):
        if 'digest' not in ev:
            require(not chained, f'event chain broken at {i}: unchained event after chained history')
            continue
        chained = True
        require(ev.get('prev') == prev and ev.get('seq') == i, f'event chain broken at {i}')
        require(event_digest(ev) == ev['digest'], f'event digest mismatch at {i}')
        prev = ev['digest']


def load_yaml(path):
    return yaml.safe_load(Path(path).read_text(encoding='utf-8-sig'))


def skill_dir(root, name):
    """Locate a role skill in video_flow/skills first, with fallback to .agents/skills."""
    root = Path(root)
    for base in (root / 'video_flow/skills', root / '.agents/skills'):
        candidate = base / name
        if (candidate / 'SKILL.md').is_file():
            return candidate
    return root / 'video_flow/skills' / name


def resolve_route(brief, routes):
    brief_check(brief)
    require(brief['style'] in routes['supported_styles'], 'unsupported style')
    specialized_styles = set(routes.get('specialized_styles', routes['supported_styles']))
    for rule in routes['rules']:
        conditions = rule['when']
        match = all(
            brief['episode_count'] >= val if key == 'episode_count_min'
            else brief['goal'] in val if key == 'goal_in'
            else brief['narrative_form'] in val if key == 'narrative_form_in'
            else brief['style'] in val if key == 'style_in'
            else brief.get(key) == val
            for key, val in conditions.items()
        )
        if match:
            require(rule['supported'], rule.get('reason', 'unsupported route'))
            tier = rule.get('capability_tier', 'specialized')
            if tier == 'specialized' and brief['style'] not in specialized_styles:
                tier = 'generic'
            return {'type': 'route', 'rule_id': rule['id'], 'writer': rule['writer'],
                    'capability_tier': tier,
                    'style': brief['style'], 'evidence': {key: brief[key] for key in
                    ('goal', 'narrative_form', 'episode_count', 'distribution', 'style')},
                    'constraints': brief['constraints']}
    raise FlowError('unsupported route: no matching supported capability')


def graph_check(workflow):
    rows = workflow['stages']
    seen = set()
    ancestors = {}
    for row in rows:
        require(row['id'] not in seen, 'duplicate stage')
        require(set(row['depends_on']) <= seen, 'stages must be acyclic and topologically ordered')
        require(set(row['inputs']) <= seen | {'brief', 'route'}, 'input has no producer')
        closure = set(row['depends_on'])
        for dependency in row['depends_on']:
            closure.update(ancestors[dependency])
        require(set(row['inputs']) - {'brief', 'route'} <= closure, 'input producer is not a declared ancestor')
        if row.get('reviews'):
            require(row['reviews'] in row['depends_on'], 'review target must be a dependency')
            require(row.get('criteria') and len(row['criteria']) == len(set(row['criteria'])), 'review needs unique criteria')
        seen.add(row['id'])
        ancestors[row['id']] = closure
    generators = {x['id'] for x in rows if not x.get('reviews')}
    targets = [x['reviews'] for x in rows if x.get('reviews')]
    require(generators == set(targets) and len(targets) == len(set(targets)), 'each generator needs exactly one review')


def initialize(run, brief, approval='key_decisions', root=ROOT, media=False, production_config=None, preset=None):
    run, root = Path(run).resolve(), Path(root).resolve()
    require(approval in {'key_decisions', 'automatic'}, 'unknown approval policy')
    require(preset in {None, 'strict', 'standard'}, 'unknown workflow preset')
    workflow = load_yaml(root / 'config/workflow.yaml')
    from .production_runtime import materialize_workflow
    production = None
    if production_config is not None:
        from .profiles import load_production_bundle
        require(media, 'production config requires --media')
        production = load_production_bundle(production_config)
        if preset is not None:
            production['production']['workflow_preset'] = preset
    dynamic = production is not None and production['production'].get('prompt_style') == 'dynamic'
    if brief.get('creative_flow_version') == 2:
        require(dynamic and production['production']['media_mode'] in ('generate','hybrid'),
                'creative flow requires a dynamic image profile; use --legacy-flow for other profiles')
    effective_preset = (production['production'].get('workflow_preset', 'strict') if production else (preset or 'strict'))
    workflow = materialize_workflow(workflow, production is not None, dynamic=dynamic, preset=effective_preset)
    if production:
        workflow['review_protocol'] = REVIEW_V1  # content-hashed in the immutable workflow snapshot
        workflow['repair_limit'] = production['production']['repair_limit']
    elif media:
        workflow = dict(workflow, delivery_level=workflow.get('delivery_level_media', 'preproduction_text_and_reference_media'))
    else:
        workflow = dict(workflow, stages=[row for row in workflow['stages'] if not row.get('media')])
    graph_check(workflow)
    routes = load_yaml(root / 'config/routes.yaml')
    route = resolve_route(brief, routes)
    require(not run.exists(), 'run directory already exists')
    skills = {route['writer'] if x['skill'] == '$writer' else x['skill'] for x in workflow['stages']}
    for x in workflow['stages']:
        skills.update((x.get('fanout') or {}).get('skill_by_kind', {}).values())
    for skill in skills:
        require((skill_dir(root, skill) / 'SKILL.md').is_file(), f'missing skill: {skill}')
    # Build in a sibling temp directory, making incomplete initialization invisible.
    tmp = run.with_name(run.name + '.init-' + uuid.uuid4().hex)
    try:
        tmp.mkdir(parents=True)
        lock = {}
        for skill in sorted(skills):
            source = skill_dir(root, skill)
            tree_digest(source)  # reject symlinks before copying
            dest = tmp / 'standard/skills' / skill
            shutil.copytree(source, dest)
            lock[skill] = tree_digest(dest)
        write(tmp / 'standard/workflow.json', workflow)
        write(tmp / 'standard/routes.json', routes)
        write(tmp / 'standard/skills.lock.json', lock)
        if production:
            write(tmp / 'standard/production.json', production)
        write(tmp / 'inputs/brief.json', brief)
        write(tmp / 'inputs/route.json', route)
        state = {'version': '0.2.0' if production else '0.1.0', 'run_id': uuid.uuid4().hex, 'sequence': 0,
                 'approval_policy': approval, 'delivery_level': workflow['delivery_level'],
                 'standard_hashes': {name: digest(tmp / 'standard' / name) for name in
                                     ('workflow.json', 'routes.json', 'skills.lock.json')},
                 'artifacts': {key: {'path': f'inputs/{key}.json', 'sha256': digest(tmp / f'inputs/{key}.json'), 'revision': 1}
                               for key in ('brief', 'route')},
                 'stages': {row['id']: {'status': 'pending', 'attempts': 0, 'task_id': None} for row in workflow['stages']},
                 'tasks': {}, 'history': [], 'events': []}
        if production:
            state['standard_hashes']['production.json'] = digest(tmp / 'standard/production.json')
        write(tmp / 'checkpoint.json', state)
        tmp.rename(run)
    except BaseException:
        if tmp.exists():
            shutil.rmtree(tmp)  # path is the freshly created, named sibling only
        raise
    return {'run': str(run), 'route': route}


def standard(run, state):
    for name, expected in state['standard_hashes'].items():
        require(digest(inside(run, 'standard/' + name, True)) == expected, 'run standard changed')
    return read(Path(run) / 'standard/workflow.json')


def artifact(run, state, name):
    require(name in state['artifacts'], f'missing artifact {name}')
    ref = state['artifacts'][name]
    path = inside(run, ref['path'], True)
    require(digest(path) == ref['sha256'], f'artifact hash mismatch: {name}')
    return read(path)


def integrity(run, state):
    standard(run, state)
    for name in state['artifacts']:
        artifact(run, state, name)
    verify_events(state)
    for file, expected in state.get('panel_reports', {}).items():
        require(digest(inside(run, file, True)) == expected, 'panel evidence changed')
    if 'style_lock' in state['artifacts']:
        lock = artifact(run, state, 'style_lock')
        for image in [lock['approved_preview'], *lock['reference_images']]:
            require(digest(inside(run, image['path'], True)) == image['sha256'], 'locked style image changed')
    if state.get('story_source'):
        ref = state['story_source']
        require(digest(inside(run, ref['path'], True)) == ref['sha256'], 'imported story source changed')


def task_roles(run, state):
    """Agent ids split by role across the whole run, from the bound task packets."""
    authors, reviewers = set(), set()
    for entry in state['tasks'].values():
        if entry.get('agent_id') is None:
            continue
        task = read(inside(run, entry['path'], True))
        (reviewers if task.get('review_target') else authors).add(entry['agent_id'])
    reviewers.update(e['agent_id'] for e in state['events'] if e.get('action') == 'panel_review')
    return authors, reviewers


def ready_rows(workflow, state):
    rows = []
    for row in workflow['stages']:
        entry = state['stages'][row['id']]
        if row.get('fanout'):
            if entry['status'] not in ('pending', 'in_progress'):
                continue
        elif entry['status'] != 'pending':
            continue
        if current_protocol(workflow):
            if row.get('fanout') and 'item_states' in entry:
                if not any(c['status'] == 'pending' and c['attempts'] <= workflow['repair_limit']
                           for c in entry['item_states'].values()):
                    continue
            elif not row.get('fanout') and entry['attempts'] > workflow['repair_limit']:
                continue
        def available(dep):
            status = state['stages'][dep]['status']
            return status == 'submitted' if row.get('reviews') == dep else status == 'accepted'
        if all(available(dep) for dep in row['depends_on']):
            rows.append(row)
    return rows


def status(run):
    state = read(Path(run) / 'checkpoint.json')
    integrity(run, state)
    workflow = standard(run, state)
    stages = {}
    for key, entry in state['stages'].items():
        row = stages[key] = dict(entry)
        if 'item_states' in entry:
            row['items_pending'] = sorted(k for k, v in entry['item_states'].items() if v['status'] != 'done')
            row['items_done'] = sorted(k for k, v in entry['item_states'].items() if v['status'] == 'done')
            row.pop('item_states', None)
            row.pop('results', None)
    ready = ready_rows(workflow, state)
    result = {'run_id': state['run_id'], 'sequence': state['sequence'], 'stages': stages,
              'ready': [x['id'] for x in ready]}
    if state.get('version') == '0.2.0':
        result['ready_items'] = {row['id']: [item['item'] for item in fanout_queue(run, state, row)
                                           if state['stages'][row['id']].get('item_states', {}).get(item['item'], {}).get('status', 'pending') == 'pending']
                                 for row in ready if row.get('fanout')}
    if current_protocol(workflow):
        result['blocked'] = []
        limit = workflow['repair_limit']
        for stage, entry in state['stages'].items():
            cells = entry.get('item_states', {None: entry})
            for item, cell in cells.items():
                block = None
                if cell['status'] in ('needs_input', 'tool_blocked'):
                    # This field describes the current pause only. Stale prior events are historical.
                    wait = state['tasks'][cell['task_id']]['pause']
                    block = dict(kind=cell['status'], task_id=cell['task_id'], reason=wait['reason'])
                elif cell['status'] == 'pending' and cell['attempts'] > limit:
                    block = dict(kind='repair_budget_exhausted', attempts=cell['attempts'], max_attempts=limit + 1)
                if block is not None:
                    result['blocked'].append(dict(stage=stage, **({'item': item} if item else {}), **block))
        # ready_rows already filters stages; filter individual siblings on the same budget.
        for stage, items in result['ready_items'].items():
            cells = state['stages'][stage].get('item_states', {})
            result['ready_items'][stage] = [key for key in items if cells.get(key, {}).get('attempts', 0) <= limit]
    return result


def fanout_queue(run, state, row):
    """Item queue for a fanout stage, derived from its locked source artifact."""
    spec = row['fanout']
    if state.get('version') == '0.2.0':
        from .production_runtime import queue, bundle
        data = {name: artifact(run, state, name) for name in row['inputs']}
        return queue(row, data, bundle(run, state))
    data = artifact(run, state, spec['source'])
    if spec.get('mode') == 'per_shot':
        # Full shot record rides along: the prompt worker must see its own shot's fields.
        return [{'item': 'PROMPT-' + it['id'], 'kind': 'video_prompt', 'shot_id': it['id'],
                 'shot': it, 'size': ''} for it in data['items']]
    if spec['source'] == 'assets':
        kinds = set(spec.get('select_kinds', []))
        flag = spec.get('reference_flag')
        chosen = [it for it in data['items'] if it.get('kind') in kinds or (flag and it.get(flag) is True)]
        sizes = spec.get('size_by_kind', {})
        rows = []
        for it in chosen:
            q = {k: v for k, v in it.items() if k != 'id'}  # full record: anchors/rules ride along
            q['item'] = it['id']
            q['kind'] = it.get('kind', '')
            q['size'] = sizes.get(it.get('kind'), spec.get('default_size', '1024x1024'))
            rows.append(q)
        return rows
    if spec['source'] == 'storyboard':
        groups = {}
        for it in data['items']:
            groups.setdefault(it['scene_id'], []).append(it)
        size = spec.get('default_size', '1280x720')
        return [{'item': 'BOARD-' + scene, 'kind': 'board', 'scene_id': scene, 'shots': shots, 'size': size}
                for scene, shots in sorted(groups.items())]
    raise FlowError('unsupported fanout source: ' + str(spec['source']))


def creative_enabled(run, state):
    return state.get('version') == '0.2.0' and artifact(run, state, 'brief').get('creative_flow_version') == 2


def attach_creative(run, state, packet):
    stage = packet['stage']
    if stage == 'story' and packet['inputs']['brief'].get('style_pending'):
        packet['style_pending'] = True
    if stage == 'story' and packet['inputs']['brief'].get('explore_ideas'):
        packet['concept'] = artifact(run, state, 'concept')
        packet['input_refs']['concept'] = state['artifacts']['concept'].copy()
    if stage == 'story_review':
        from .creative import verified_summary
        packet['review_bundle'] = verified_summary(run, state)
    if stage in ('story', 'story_review'):
        return
    lock = artifact(run, state, 'style_lock')
    packet['style_lock'] = lock
    if packet['artifact_type'] == 'media_item':
        for image in [lock['approved_preview'], *lock['reference_images']]:
            path = inside(run, image['path'], True)
            require(digest(path) == image['sha256'], 'style reference changed')
            packet['fanout']['reference_images'].append(dict(
                reference_key=image.get('id', 'STYLE_PREVIEW'), role='仅风格参考',
                absolute_path=str(path), sha256=image['sha256'], file=image['path'],
                canonical_name=path.name, asset_kind='style'))
    packet['input_refs']['style_lock'] = state['artifacts']['style_lock'].copy()


def dispatch(run, stage, item=None, executor_type='agent'):
    run = Path(run)
    with transaction(run) as state:
        integrity(run, state)
        workflow = standard(run, state)
        rows = {x['id']: x for x in ready_rows(workflow, state)}
        require(stage in rows, f'stage not ready: {stage}')
        row = rows[stage]
        require(executor_type in ('agent', 'import'), 'unknown executor type')
        require(executor_type == 'agent' or (state.get('version') == '0.2.0' and row.get('fanout') and row.get('item_artifact', 'media_item') == 'media_item'), 'import executor requires v0.2 media item')
        if row.get('fanout'):
            return dispatch_item(run, state, workflow, row, item, executor_type)
        require(state['stages'][stage]['attempts'] <= workflow['repair_limit'], 'repair budget exhausted')
        route = artifact(run, state, 'route')
        skill = route['writer'] if row['skill'] == '$writer' else row['skill']
        lock = read(run / 'standard/skills.lock.json')
        require(tree_digest(run / 'standard/skills' / skill) == lock[skill], 'skill hash mismatch')
        task_id = 'TASK-' + uuid.uuid4().hex
        packet = {'task_id': task_id, 'stage': stage, 'role': row['role'], 'skill': skill,
                  'skill_sha256': lock[skill], 'skill_path': str((run / 'standard/skills' / skill / 'SKILL.md').resolve()),
                  'artifact_type': row['artifact_type'], 'context_mode': 'fresh', 'inputs': {}, 'input_refs': {},
                  'output_root': str((run / 'work' / task_id).resolve()), 'review_target': row.get('reviews'),
                  'review_criteria': row.get('criteria', []),
                  'scope': 'Only write candidate.json and receipt.json under output_root; do not change checkpoint or accept/approve stages.'}
        for key in row['inputs']:
            packet['inputs'][key] = artifact(run, state, key)
            packet['input_refs'][key] = state['artifacts'][key].copy()
        if creative_enabled(run, state):
            attach_creative(run, state, packet)
        if row.get('reviews') and current_protocol(workflow):
            packet['review_protocol'] = REVIEW_V1
            if packet['inputs'][row['reviews']].get('type') == 'media':
                packet['evidence_contract'] = ('Open each current target file. Provide observations '
                    '[{target_id,media_sha256,observation}], one concrete visible detail per image. '
                    'Cannot inspect? Pause as needs_input/tool_blocked; never submit a visual pass.')
            if packet['inputs'][row['reviews']].get('type') in ('media', 'fanout_set'):
                packet['repair_contract'] = ('On revise, repair={scope:"items",target_ids:[...]}, with matching '
                    'issue target_ids; only an explicitly global correction uses {scope:"all",reason:"..."}.')
        if stage in ('story', 'story_review') and state.get('story_source'):
            ref = state['story_source'].copy()
            packet['inputs']['story_source'] = {'text': inside(run, ref['path'], True).read_text(encoding='utf-8'), **ref}
            packet['input_refs']['story_source'] = ref
        # Revision repair receives the prior review and/or explicit user request, not unrelated history.
        if not row.get('reviews'):
            feedback = state['stages'][stage].get('feedback')
            if feedback:
                path = inside(run, feedback['path'], True)
                require(digest(path) == feedback['sha256'], 'feedback hash mismatch')
                packet['repair_feedback'] = read(path)
            _apply_user_revision(run, state['stages'][stage], packet)
        packet['input_hashes'] = {k: v['sha256'] for k, v in packet['input_refs'].items()}
        if state.get('version') == '0.2.0':
            from .production_runtime import enrich_packet
            enrich_packet(packet, run, state)
        from .templates import write_candidate_template
        tpl_path = write_candidate_template(run, packet)
        packet['template_path'] = str(tpl_path.resolve())
        path = run / 'tasks' / (task_id + '.json')
        write(path, packet)
        (run / 'work' / task_id).mkdir(parents=True)
        state['tasks'][task_id] = {'path': path.relative_to(run).as_posix(), 'sha256': digest(path), 'agent_id': None, 'status': 'dispatched'}
        state['stages'][stage].update(status='dispatched', task_id=task_id)
        state['stages'][stage]['attempts'] += 1
        event(state, 'dispatch', stage=stage, task_id=task_id)
        return packet


def dispatch_item(run, state, workflow, row, item, executor_type='agent'):
    """One fanout item = one bounded task packet with only that item's content."""
    require(text(item), 'fanout stage requires an item id (see status items_pending)')
    entry = state['stages'][row['id']]
    if 'item_states' not in entry:
        queue = fanout_queue(run, state, row)
        require(queue, 'fanout source produced no items')
        entry['item_states'] = {q['item']: {'status': 'pending', 'attempts': 0, 'task_id': None} for q in queue}
        entry['results'] = {}
    require(item in entry['item_states'], 'unknown fanout item: ' + item)
    cell = entry['item_states'][item]
    require(cell['status'] == 'pending', 'item is not pending: ' + item)
    require(cell['attempts'] < workflow['repair_limit'] + 1, 'item repair budget exhausted: ' + item)
    queue = {q['item']: q for q in fanout_queue(run, state, row)}
    require(set(queue) == set(entry['item_states']), 'fanout source changed after queue was built')
    spec = queue[item]
    skill = row['fanout'].get('skill_by_kind', {}).get(spec['kind'], row['skill'])
    lock = read(run / 'standard/skills.lock.json')
    require(tree_digest(run / 'standard/skills' / skill) == lock[skill], 'skill hash mismatch')
    task_id = 'TASK-' + uuid.uuid4().hex
    fanout = {'item': item, 'kind': spec['kind']}
    if row.get('item_artifact', 'media_item') == 'media_item':
        fanout.update({'size': spec['size'], 'target_file': f"media/{row['id']}/{item}.png",
                       'profile': workflow.get('media_profile', {})})
    elif state.get('version') == '0.2.0':
        fanout['video_id'] = spec['video_id']
    else:
        fanout['shot_id'] = spec['shot_id']
    packet = {'task_id': task_id, 'stage': row['id'], 'role': row['role'], 'skill': skill,
              'skill_sha256': lock[skill], 'skill_path': str((run / 'standard/skills' / skill / 'SKILL.md').resolve()),
              'artifact_type': row.get('item_artifact', 'media_item'), 'context_mode': 'fresh', 'inputs': {}, 'input_refs': {},
              'output_root': str((run / 'work' / task_id).resolve()), 'review_target': None, 'review_criteria': [],
              'fanout': fanout,
              'scope': ('Generate exactly one image for this item at the target file; write only candidate.json and receipt.json under output_root.'
                        if 'target_file' in fanout else
                        'Write the text artifact for this single item; write only candidate.json and receipt.json under output_root.')}
    slice_rules = row['fanout'].get('slice_inputs') or {}
    for key in row['inputs']:
        if key == row['fanout']['source']:
            continue
        data = artifact(run, state, key)
        rule = slice_rules.get(key)
        if rule and 'shot' in spec:
            if rule['by'] == 'shot_id':
                one = next((x for x in data.get('items', []) if x.get('shot_id') == spec['shot_id']), None)
                require(one is not None, f"{key} has no entry for {spec['shot_id']}")
                packet['inputs'][key] = {'type': data.get('type'), 'items': [one]}
            elif rule['by'] == 'board_for_shot':
                board_id = 'BOARD-' + spec['shot'].get('scene_id', '')
                rows = [x for x in data.get('items', []) if x.get('item') == board_id]
                require(rows, f"{key} has no entry for {board_id}")
                packet['inputs'][key] = {'type': 'media', 'items': rows}
            else:
                raise FlowError('unknown slice rule: ' + rule['by'])
        else:
            packet['inputs'][key] = data
        packet['input_refs'][key] = state['artifacts'][key].copy()
    packet['input_refs'][row['fanout']['source']] = state['artifacts'][row['fanout']['source']].copy()
    packet['inputs'][row['fanout']['source']] = spec  # sliced single item, never the whole artifact
    if state.get('version') == '0.2.0':
        from .production_runtime import bundle, enrich_packet, slice_packet
        from .registry import canonical_filename, safe_name
        config = bundle(run, state)
        if row.get('item_artifact', 'media_item') == 'media_item' and executor_type == 'agent':
            media_mode = config['production']['media_mode']
            provider_exec = config['provider'].get('execution_mode')
            codex_ready = media_mode in ('generate', 'hybrid') and provider_exec == 'codex_native'
            require(media_mode == 'mock' or codex_ready,
                    'media requires import-media; automatic image provider is not registered (use --mode codex for Codex native image generation)')
        artifacts = {key: artifact(run, state, key) for key in row['inputs']}
        packet['inputs'], references = slice_packet(row, spec, artifacts, run, config)
        if row['fanout']['mode'] == 'per_board' and config['production'].get('prompt_style') == 'dynamic':
            spec = packet['inputs']['production_plan']['boards'][0]
        reference_images = [
            {'reference_key': ref['reference_key'], 'canonical_name': ref['canonical_name'],
             'asset_kind': ref.get('asset_kind', ''), 'role': ref['role'],
             'file': ref['file'], 'absolute_path': str(inside(run, ref['file'], True)),
             'sha256': ref['sha256']}
            for ref in references
        ]
        packet['fanout'].update(spec=spec, references=references, reference_images=reference_images,
                                revision=cell['attempts']+1,
                                image_fit=config['production'].get('image_fit', 'exact'))
        packet['executor_type'] = executor_type
        packet['fanout']['profile'] = config['provider']
        codex_gen = (executor_type == 'agent' and config['production']['media_mode'] in ('generate', 'hybrid')
                     and config['provider'].get('execution_mode') == 'codex_native')
        packet['scope'] = ('Import exactly one supplied image; retain independent visual review.' if executor_type == 'import' else
                           'Generate exactly one image for this item using Codex image generation and the supplied reference_images; run prepare-media or write candidate.json. Independent visual review remains required.' if codex_gen and 'target_file' in fanout else
                           'Execute only the locked mock media fixture; never invoke a paid provider.' if 'target_file' in fanout else
                           'Write the reference-bound video prompt for this segment; no video generation.')
        if 'target_file' in fanout:
            revision = cell['attempts']+1
            filename = (safe_name(item) + f'_r{revision:03d}.png' if spec['kind'] == 'board' else
                        canonical_filename(spec['asset']['id'], spec['asset']['display_name'], spec['state_id'], spec['view'], revision))
            packet['fanout']['target_file'] = f"media/{row['id']}/{task_id}/{filename}"
        enrich_packet(packet, run, state)
    feedback = entry.get('feedback')
    if feedback and cell['attempts'] > 0:
        path = inside(run, feedback['path'], True)
        require(digest(path) == feedback['sha256'], 'feedback hash mismatch')
        feedback_value = read(path)
        if current_protocol(workflow):
            r = feedback_value.get('repair', {})
            if r.get('scope') == 'all' or item in r.get('target_ids', []):
                # Cropping the inline review avoids exposing sibling observations or issues.
                issues = []
                for issue in feedback_value['issues']:
                    keys = issue.get('target_ids')
                    if keys is None:  # unscoped issues are legal only with explicit global repair
                        issues.append(dict(issue))
                    elif item in keys:
                        issues.append(dict(issue, target_ids=[item]))
                packet['repair_feedback'] = {
                    'item': item, 'scope': r['scope'], 'issues': issues,
                    'observations': [v for v in feedback_value.get('observations', []) if v['target_id'] == item]}
                if r['scope'] == 'all':
                    packet['repair_feedback']['reason'] = r['reason']
        else:
            packet['repair_feedback'] = feedback_value
    _apply_user_revision(run, entry, packet, item=item)
    if creative_enabled(run, state):
        attach_creative(run, state, packet)
        if row['id'] in ('board_media', 'video_prompts'):
            from .continuity import attach
            attach(run, state, packet, artifacts)
        if row['id'] == 'board_media' and executor_type == 'agent':
            from .creative import edit_reference
            previous = packet.get('repair_feedback', {}).get('previous', {}).get('artifact')
            edit_reference(run, packet, previous or cell.get('previous_board'))
    packet['input_hashes'] = {k: v['sha256'] for k, v in packet['input_refs'].items()}
    if executor_type == 'agent':
        from .templates import write_candidate_template
        tpl_path = write_candidate_template(run, packet)
        packet['template_path'] = str(tpl_path.resolve())
    path = run / 'tasks' / (task_id + '.json')
    write(path, packet)
    (run / 'work' / task_id).mkdir(parents=True)
    state['tasks'][task_id] = {'path': path.relative_to(run).as_posix(), 'sha256': digest(path), 'agent_id': None, 'status': 'dispatched', 'item': item}
    cell.update(status='dispatched', task_id=task_id)
    cell['attempts'] += 1
    entry['status'] = 'in_progress'
    event(state, 'dispatch', stage=row['id'], task_id=task_id, item=item)
    return packet


def stage_owns_task(stage_entry, task_id):
    if 'item_states' in stage_entry:
        return any(cell.get('task_id') == task_id for cell in stage_entry['item_states'].values())
    return stage_entry.get('task_id') == task_id


def task_load(run, state, task_id):
    require(task_id in state['tasks'], 'unknown task')
    entry = state['tasks'][task_id]
    path = inside(run, entry['path'], True)
    require(digest(path) == entry['sha256'], 'task packet hash mismatch')
    task = read(path)
    require(stage_owns_task(state['stages'][task['stage']], task_id), 'stale task')
    return entry, task


def _bind_in_tx(run, state, task_id, agent_id):
    require(text(agent_id), 'agent id required')
    entry, task = task_load(run, state, task_id)
    if task.get('executor_type') == 'import':
        require(agent_id == 'import:' + task_id, 'import task must bind its actual deterministic operation identity')
    else:
        require(not agent_id.startswith('import:'), 'import identity is reserved for import operations')
    require(entry['status'] == 'dispatched' and entry['agent_id'] is None, 'task already bound or closed')
    # Run-wide role isolation: no agent may review anything it (or its id) authored.
    authors, reviewers = task_roles(run, state)
    if task.get('review_bundle'):
        require(agent_id not in {r['reviewer_id'] for r in task['review_bundle']['role_reviews'].values()},
                'synthesis requires a fresh reviewer')
    if task['review_target']:
        require(agent_id not in authors, 'reviewer must differ from any author of this run')
    else:
        require(agent_id not in reviewers, 'author id must not already be a reviewer of this run')
    entry['agent_id'] = agent_id
    entry['status'] = 'running'
    stage = state['stages'][task['stage']]
    if 'item_states' in stage:
        stage['item_states'][entry['item']]['status'] = 'running'
    else:
        stage['status'] = 'running'
    event(state, 'bind', task_id=task_id, agent_id=agent_id)
    return entry, task


def bind(run, task_id, agent_id):
    require(text(agent_id), 'agent id required')
    with transaction(run) as state:
        integrity(run, state)
        _bind_in_tx(run, state, task_id, agent_id)
    return {'task_id': task_id, 'agent_id': agent_id}


def descendants(workflow, stage):
    found = {stage}
    for row in workflow['stages']:
        if set(row['depends_on']) & found or set(row['inputs']) & found:
            found.add(row['id'])
    return found


def invalidate_state(state, workflow, stage, reason):
    for key in descendants(workflow, stage):
        row = state['stages'][key]
        if row.get('task_id'):
            state['tasks'][row['task_id']]['status'] = 'stale'
        for cell in row.get('item_states', {}).values():
            if cell.get('task_id'):
                state['tasks'][cell['task_id']]['status'] = 'stale'
        if key in state['artifacts']:
            state['history'].append({'stage': key, **state['artifacts'].pop(key)})
        row.update(status='pending', task_id=None)
        row.pop('approval', None)
        row.pop('item_states', None)
        row.pop('results', None)
        row.pop('feedback', None)
        row.pop('user_revision', None)
        row.pop('item_revisions', None)
    event(state, 'invalidate', stage=stage, reason=reason)


def _record_user_revision(run, state, stage, reason, item=None):
    '''Pin the requested change separately from current creative inputs.'''
    entry = state['stages'][stage]
    previous_ref = state['artifacts'].get(stage)
    if previous_ref is None:
        previous_ref = next(({k: v for k, v in old.items() if k != 'stage'}
                             for old in reversed(state['history']) if old['stage'] == stage), None)
    value = {'source': 'user', 'scope': 'item' if item is not None else 'stage',
             'reason': reason, 'previous_ref': previous_ref}
    if item is not None:
        value['item'] = item
        if item in entry['results']:
            value['previous_item'] = entry['results'][item]
    elif 'results' in entry:
        value['previous_items'] = entry['results']
    path = run / 'artifacts' / stage / ('revision-request-' + uuid.uuid4().hex + '.json')
    write(path, value)
    return {'path': path.relative_to(run).as_posix(), 'sha256': digest(path)}


def _apply_user_revision(run, entry, packet, item=None):
    ref = entry.get('item_revisions', {}).get(item) or entry.get('user_revision')
    if not ref:
        return
    path = inside(run, ref['path'], True)
    require(digest(path) == ref['sha256'], 'revision request hash mismatch')
    revision = read(path)
    feedback = {key: revision[key] for key in ('source', 'scope', 'reason')}
    if item is not None:
        feedback['item'] = item
    previous_ref = revision['previous_ref']
    if previous_ref:
        path = inside(run, previous_ref['path'], True)
        require(digest(path) == previous_ref['sha256'], 'previous revision hash mismatch')
        value = read(path)
        if item is not None:
            value = next((row for row in value.get('items', []) if row.get('item') == item), None)
        if value is not None:
            feedback['previous'] = {'artifact': value}
            if item is None:
                feedback['previous']['ref'] = previous_ref
            else:
                # Bind the historical item without telling a worker to open
                # the whole assembled artifact, which also contains siblings.
                feedback['previous']['aggregate_revision'] = previous_ref['revision']
                feedback['previous']['aggregate_sha256'] = previous_ref['sha256']
    # A completed item in a partially assembled stage may be newer than the
    # last aggregate. Surface only that item and do not mislabel its revision.
    if item is not None:
        local = revision.get('previous_item', revision.get('previous_items', {}).get(item))
        if local is not None and local != feedback.get('previous', {}).get('artifact'):
            feedback['previous'] = {'artifact': local}
    if 'repair_feedback' in packet:
        feedback['independent_review'] = packet['repair_feedback']
    packet['repair_feedback'] = feedback


def invalidate_item(run, stage, item, reason):
    """Reopen exactly one fanout item; its siblings keep their accepted results."""
    require(text(reason), 'invalidation reason required')
    run = Path(run)
    with transaction(run) as state:
        integrity(run, state)
        workflow = standard(run, state)
        require(stage in state['stages'], 'unknown stage')
        row = next(x for x in workflow['stages'] if x['id'] == stage)
        require(row.get('fanout'), 'stage is not a fanout stage')
        entry = state['stages'][stage]
        require('item_states' in entry and item in entry['item_states'], 'unknown fanout item: ' + str(item))
        cell = entry['item_states'][item]
        request = _record_user_revision(run, state, stage, reason, item)
        entry.setdefault('item_revisions', {})[item] = request
        if cell.get('task_id'):
            state['tasks'][cell['task_id']]['status'] = 'stale'
        entry['results'].pop(item, None)
        entry['item_states'][item] = {'status': 'pending', 'attempts': cell['attempts'], 'task_id': None}
        if stage in state['artifacts']:
            state['history'].append({'stage': stage, **state['artifacts'].pop(stage)})
        entry['status'] = 'in_progress'
        entry.pop('approval', None)
        invalidate_downstream(run, state, workflow, stage, {item})
        event(state, 'invalidate_item', stage=stage, item=item, reason=reason)
    return status(run)


def invalidate(run, stage, reason, item=None):
    if item is not None:
        return invalidate_item(run, stage, item, reason)
    require(text(reason), 'invalidation reason required')
    run = Path(run)
    with transaction(run) as state:
        integrity(run, state)
        workflow = standard(run, state)
        require(stage in state['stages'], 'unknown stage')
        row = next(x for x in workflow['stages'] if x['id'] == stage)
        # Invalidating a review must reopen its target, not leave an accepted source orphaned.
        origin = row.get('reviews', stage)
        request = _record_user_revision(run, state, origin, reason)
        invalidate_state(state, workflow, origin, reason)
        if origin in ('story', 'style') and creative_enabled(run, state):
            for name in ('style_lock', 'style_flow'):
                if name in state['artifacts']:
                    old = state['artifacts'].pop(name)
                    snapshot = run / 'history' / (old['sha256'] + '.json')
                    write(snapshot, read(inside(run, old['path'], True)))
                    state['history'].append(dict(stage=name, path=snapshot.relative_to(run).as_posix(),
                                                 revision=old['revision'], sha256=digest(snapshot)))
            intake = artifact(run, state, 'style_intake')
            value = dict(schema_version='1.0', type='style_flow', status='analysis_pending',
                         source_kind=intake['source_kind'], analysis=None, proposals=[], lock=None)
            write(run / 'style/style_state.json', value)
            state['artifacts']['style_flow'] = dict(path='style/style_state.json', revision=1,
                                                   sha256=digest(run / 'style/style_state.json'))
        state['stages'][origin]['user_revision'] = request
    return {'invalidated_from': origin}


def _validate_candidate(run, state, workflow, task, row, candidate):
    require(isinstance(candidate, dict), 'candidate must be an object')
    require(candidate.get('task_id') == task['task_id'], 'candidate task mismatch')
    normalized_item = None
    if row.get('reviews'):
        target = row['reviews']
        if task.get('review_bundle', {}).get('verdict') == 'revise':
            require(candidate.get('verdict') == 'revise', 'independent script review requires revision')
        review_check(candidate, task['inputs'][target], task['input_hashes'][target], row['criteria'])
        if current_protocol(workflow):
            review_v1_check(candidate, task['inputs'][target], lambda r: digest(inside(run, r['file'], True)))
        elif state.get('version') == '0.2.0':
            for issue in candidate['issues']:
                if 'target_ids' in issue:
                    require(isinstance(issue['target_ids'], list) and all(text(x) for x in issue['target_ids']), 'target_ids must be a string array')
    elif state.get('version') == '0.2.0':
        from .production_runtime import accept_item, check_artifact, bundle
        require(candidate.get('schema_version') == '0.2.0', 'candidate schema_version must be 0.2.0')
        if row.get('fanout'):
            normalized_item = accept_item(candidate, task, run)
        else:
            check_artifact(candidate, row['artifact_type'], task['inputs'], bundle(run, state))
    elif row.get('fanout') and row.get('item_artifact', 'media_item') == 'media_item':
        media_item_check(candidate)
        require(candidate['item'] == task['fanout']['item'], 'candidate item mismatch')
        require(candidate['file'] == task['fanout']['target_file'], 'candidate file must be the packet target file')
        media_path = inside(run, candidate['file'], True)
        require(digest(media_path) == candidate['sha256'], 'media file hash mismatch')
    elif row.get('fanout'):
        video_prompt_check(candidate)
        require(candidate['item'] == task['fanout']['item'], 'candidate item mismatch')
        require(candidate['shot_id'] == task['fanout']['shot_id'], 'candidate shot mismatch')
    else:
        artifact_check(candidate, row['artifact_type'], task['inputs'])
    return normalized_item


def _check_task_preconditions(run, state, task):
    lock = read(run / 'standard/skills.lock.json')
    require(tree_digest(run / 'standard/skills' / task['skill']) == lock[task['skill']], 'skill changed after dispatch')
    for key, ref in task['input_refs'].items():
        current = state.get('story_source') if key == 'story_source' else state['artifacts'].get(key)
        require(current == ref, 'input revision changed')


def verify_candidate(run, task_id):
    """Read-only schema and contract self-check for a worker's candidate.json before submission."""
    run = Path(run)
    state = read(run / 'checkpoint.json')
    integrity(run, state)
    workflow = standard(run, state)
    entry, task = task_load(run, state, task_id)
    require(entry['status'] in ('dispatched', 'running'), 'task is not active')
    _check_task_preconditions(run, state, task)
    base = run / 'work' / task_id
    path = inside(base, 'candidate.json', True)
    extra = sorted(p.name for p in base.iterdir() if p.name not in {'candidate.json', 'receipt.json'})
    require(not extra, f'unexpected files in work dir: {", ".join(extra)}')
    candidate = read(path)
    row = next(x for x in workflow['stages'] if x['id'] == task['stage'])
    _validate_candidate(run, state, workflow, task, row, candidate)
    return {'status': 'ok', 'task_id': task_id, 'stage': task['stage'],
            'item': task.get('fanout', {}).get('item'),
            'candidate_sha256': digest(path), 'work_dir_clean': True}


def _submit_in_tx(run, state, workflow, entry, task, *, auto_receipt=False):
    task_id = task['task_id']
    require(entry['status'] == 'running' and entry['agent_id'], 'task must be bound and running')
    _check_task_preconditions(run, state, task)
    base = run / 'work' / task_id
    path = inside(base, 'candidate.json', True)
    extra = sorted(p.name for p in base.iterdir() if p.name not in {'candidate.json', 'receipt.json'})
    require(not extra, f'unexpected files in work dir: {", ".join(extra)}')
    candidate = read(path)
    require(isinstance(candidate, dict), 'candidate and receipt must be objects')
    row = next(x for x in workflow['stages'] if x['id'] == task['stage'])
    if auto_receipt and row.get('fanout') and row.get('item_artifact', 'media_item') == 'media_item':
        if candidate.get('file'):
            media_path = inside(run, candidate['file'], True)
            updated = False
            fit = task.get('production', {}).get('production', {}).get('image_fit', 'exact')
            if state.get('version') == '0.2.0' and fit != 'exact':
                from .media import normalize_image
                info = normalize_image(media_path, media_path, task['fanout']['size'], fit=fit)
                if info.get('normalized'):
                    candidate = dict(candidate, sha256=info['sha256'],
                                     original_dimensions=f"{info['original_width']}x{info['original_height']}",
                                     image_fit=fit)
                    updated = True
            if candidate.get('sha256') in (None, '', 'auto'):
                candidate = dict(candidate, sha256=digest(media_path))
                updated = True
            if updated:
                write(path, candidate)
    normalized_item = _validate_candidate(run, state, workflow, task, row, candidate)
    receipt_file = base / 'receipt.json'
    if auto_receipt and not receipt_file.exists():
        receipt = {
            'task_id': task_id,
            'agent_id': entry['agent_id'],
            'skill_sha256': task['skill_sha256'],
            'input_hashes': task['input_hashes'],
            'output_sha256': digest(path),
        }
        write(receipt_file, receipt)
    receipt_path = inside(base, 'receipt.json', True)
    receipt = read(receipt_path)
    require(isinstance(receipt, dict), 'candidate and receipt must be objects')
    require(receipt.get('task_id') == task_id and receipt.get('agent_id') == entry['agent_id'], 'receipt actor/task mismatch')
    require(receipt.get('skill_sha256') == task['skill_sha256'], 'receipt skill mismatch')
    require(receipt.get('input_hashes') == task['input_hashes'], 'receipt inputs mismatch')
    require(receipt.get('output_sha256') == digest(path), 'receipt output hash mismatch')
    revision = 1 + sum(x['stage'] == row['id'] for x in state['history'])
    dest = run / 'artifacts' / row['id'] / f'{revision}-{task_id}.json'
    receipt_dest = dest.with_name(dest.stem + '-receipt.json')
    write(dest, candidate)
    write(receipt_dest, receipt)
    ref = {'path': dest.relative_to(run).as_posix(), 'sha256': digest(dest), 'revision': revision}
    entry.update(status='submitted', receipt_path=receipt_dest.relative_to(run).as_posix(), receipt_sha256=digest(receipt_dest))
    if row.get('fanout'):
        stage_entry = state['stages'][row['id']]
        item = task['fanout']['item']
        stage_entry['item_states'][item].update(status='done')
        if normalized_item is not None:
            stage_entry['results'][item] = normalized_item
        elif row.get('item_artifact', 'media_item') == 'media_item':
            stage_entry['results'][item] = {'item': item, 'kind': task['fanout']['kind'],
                                            'file': candidate['file'], 'sha256': candidate['sha256'],
                                            'prompt': candidate['prompt'], 'size': task['fanout']['size'],
                                            'model': candidate.get('model') or task['fanout']['profile'].get('model', ''),
                                            'quality': candidate.get('quality') or task['fanout']['profile'].get('quality', '')}
        else:
            stage_entry['results'][item] = dict(candidate)
        pending = [key for key, cell in stage_entry['item_states'].items() if cell['status'] != 'done']
        if not pending:
            if row.get('item_artifact', 'media_item') == 'media_item':
                assembled = {'type': 'media', 'stage': row['id'], 'source': row['fanout']['source'],
                             'profile': workflow.get('media_profile', {}),
                             'items': [stage_entry['results'][key] for key in sorted(stage_entry['results'])]}
                media_check(assembled, set(stage_entry['item_states']))
            else:
                assembled = {'type': 'fanout_set', 'stage': row['id'], 'source': row['fanout']['source'],
                             'items': [stage_entry['results'][key] for key in sorted(stage_entry['results'])]}
                fanout_set_check(assembled, set(stage_entry['item_states']))
            revision_a = 1 + sum(x['stage'] == row['id'] for x in state['history'])
            dest_a = run / 'artifacts' / row['id'] / f'{revision_a}-assembled.json'
            write(dest_a, assembled)
            state['artifacts'][row['id']] = {'path': dest_a.relative_to(run).as_posix(),
                                             'sha256': digest(dest_a), 'revision': revision_a}
            stage_entry['status'] = 'submitted'
            ref = state['artifacts'][row['id']]
    else:
        state['artifacts'][row['id']] = ref
        state['stages'][row['id']]['status'] = 'submitted'
    if row.get('reviews'):
        target = row['reviews']
        if candidate['verdict'] == 'revise':
            target_row = next(x for x in workflow['stages'] if x['id'] == target)
            if target_row.get('fanout'):
                media_revise(state, workflow, target, ref, candidate, run)
            else:
                invalidate_state(state, workflow, target, 'independent review requested revision')
                state['stages'][target]['feedback'] = ref
        else:
            needs_approval = row.get('human_gate') and state['approval_policy'] == 'key_decisions'
            state['stages'][row['id']]['status'] = 'awaiting_approval' if needs_approval else 'accepted'
            state['stages'][target]['status'] = 'quality_passed' if needs_approval else 'accepted'
    event(state, 'submit', task_id=task_id, sha256=ref['sha256'])


def submit(run, task_id):
    run = Path(run)
    with transaction(run) as state:
        integrity(run, state)
        workflow = standard(run, state)
        entry, task = task_load(run, state, task_id)
        _submit_in_tx(run, state, workflow, entry, task, auto_receipt=False)
    return status(run)


def complete(run, task_id, agent_id):
    """Atomic Codex completion: bind real agent_id if unbound, compute receipt if absent, validate and submit."""
    run = Path(run)
    require(text(agent_id), 'agent id required')
    with transaction(run) as state:
        integrity(run, state)
        workflow = standard(run, state)
        entry, task = task_load(run, state, task_id)
        if entry['status'] == 'dispatched' and entry['agent_id'] is None:
            entry, task = _bind_in_tx(run, state, task_id, agent_id)
        else:
            require(entry['status'] == 'running' and entry['agent_id'] == agent_id,
                    'task already bound to a different agent or closed')
        _submit_in_tx(run, state, workflow, entry, task, auto_receipt=True)
    return status(run)


def media_revise(state, workflow, target, review_ref, review, run=None):
    """A revise on a fanout media artifact reopens only the items the review cites."""
    entry = state['stages'][target]
    require('item_states' in entry, 'media stage lost its item queue')
    if current_protocol(workflow):
        cited = validate_item_feedback(review, set(entry['item_states']))
    elif state.get('version') == '0.2.0':
        cited = {item for issue in review.get('issues', []) for item in issue.get('target_ids', [])}
        require(cited <= set(entry['item_states']), 'review cites unknown target_ids')
    else:
        cited = {item for item in entry['item_states']
                 if any(item in str(issue.get('location', '')) for issue in review.get('issues', []))}
    reset = cited if current_protocol(workflow) else (cited or set(entry['item_states']))
    for item in reset:
        cell = entry['item_states'][item]
        if cell.get('task_id'):
            state['tasks'][cell['task_id']]['status'] = 'stale'
        previous = entry['results'].pop(item, None)
        entry['item_states'][item] = {'status': 'pending', 'attempts': cell['attempts'], 'task_id': None}
        if target == 'board_media' and previous:
            entry['item_states'][item]['previous_board'] = previous
    if target in state['artifacts']:
        state['history'].append({'stage': target, **state['artifacts'].pop(target)})
    entry['status'] = 'in_progress'
    entry['feedback'] = review_ref
    invalidate_downstream(run, state, workflow, target, reset)


def invalidate_downstream(run, state, workflow, origin, changed_keys):
    from .dependency_index import reset_stage, invalidate_dependents
    keys = descendants(workflow, origin) - {origin}
    if state.get('version') == '0.2.0' and run is not None:
        def reader(task_id):
            return read(inside(run, state['tasks'][task_id]['path'], True))
        return invalidate_dependents(state, workflow, origin, changed_keys, reader, keys)
    for key in keys:
        reset_stage(state, key)
    return {key: 'all' for key in keys}


def approve(run, stage, actor, reason):
    require(text(actor) and text(reason), 'approval requires actor and reason from user decision')
    with transaction(run) as state:
        integrity(run, state)
        row = next((x for x in standard(run, state)['stages'] if x['id'] == stage), None)
        require(row is not None and row.get('reviews'), 'approve requires a review stage')
        require(state['stages'][stage]['status'] == 'awaiting_approval', 'stage not awaiting approval')
        state['stages'][stage].update(status='accepted', approval={'actor': actor, 'reason': reason,
                     'artifact_sha256': state['artifacts'][row['reviews']]['sha256']})
        state['stages'][row['reviews']]['status'] = 'accepted'
        event(state, 'approve', stage=stage, actor=actor, reason=reason)
    return status(run)


def retry(run, task_id, reason, kind='rework'):
    """Content rework consumes an attempt; dependency pauses retain the same pending operation."""
    require(text(reason), 'retry reason required')
    with transaction(run) as state:
        workflow = standard(run, state)
        entry, task = task_load(run, state, task_id)
        require(entry['status'] in {'running', 'dispatched'}, 'only active tasks can retry')
        row = next(x for x in workflow['stages'] if x['id'] == task['stage'])
        require(kind in ('rework', 'needs_input', 'tool_blocked'), 'unknown retry kind')
        stage = state['stages'][row['id']]
        cell = stage['item_states'][entry['item']] if 'item_states' in stage else stage
        if kind != 'rework':
            require(current_protocol(workflow), 'historical run does not support resumable pauses')
            entry['pause'] = dict(reason=reason, previous=entry['status'])
            entry['status'] = cell['status'] = kind
            event(state, 'pause', task_id=task_id, kind=kind, reason=reason)
        else:
            entry['status'] = 'stale'
            cell.update(status='pending', task_id=None)
            event(state, 'retry', task_id=task_id, reason=reason)
    return status(run)


def resume(run, task_id, reason):
    """Continue the original operation, never authorize generation or accept a candidate."""
    require(text(reason), 'resume requires a resolution')
    with transaction(run) as state:
        integrity(run, state)
        entry, task = task_load(run, state, task_id)
        require(entry['status'] in ('needs_input', 'tool_blocked'), 'task is not paused')
        stage = state['stages'][task['stage']]
        cell = stage['item_states'][entry['item']] if 'item_states' in stage else stage
        previous = entry['pause']['previous']
        require(previous in ('dispatched', 'running'), 'invalid pause origin')
        for key, ref in task['input_refs'].items():
            current = state.get('story_source') if key == 'story_source' else state['artifacts'].get(key)
            require(current == ref, 'input revision changed; invalidate and dispatch instead')
        del entry['pause']
        cell['status'] = entry['status'] = previous
        event(state, 'resume', task_id=task_id, reason=reason)
    return status(run)


def preview(run, out=None):
    from .preview import render_preview
    return render_preview(run, out=out)


def package(run, format=None, out=None, target='seedance25'):
    run = Path(run)
    require(target in ('seedance25', 'universal', 'kling'), f'unknown package target: {target}')
    with transaction(run) as state:
        integrity(run, state)
        require(all(row['status'] == 'accepted' for row in state['stages'].values()), 'all stages must be accepted before delivery')
        for task_id, entry in state['tasks'].items():
            if entry['status'] == 'stale':
                continue
            task_load(run, state, task_id)
            require(entry.get('receipt_path') and digest(inside(run, entry['receipt_path'], True)) == entry['receipt_sha256'], 'receipt integrity mismatch')
        if format == 'external-production' or (format is None and state.get('version') == '0.2.0'):
            require(state.get('version') == '0.2.0', 'external production export requires a v0.2 run')
            from .delivery import export_production_package
            from .exporters import export_target_package
            from .production_runtime import bundle
            report = audit(run)
            require(report['status'] == 'clean', 'run audit failed: ' + '; '.join(report['violations']))
            artifacts = {name: artifact(run, state, name) for name in state['artifacts']}
            voice_handoff = run / 'artifacts/voice_handoff/1.json'
            if voice_handoff.is_file():
                artifacts['voice_handoff'] = read(voice_handoff)
            if out is None:
                (run / 'deliveries').mkdir(exist_ok=True)
                out = run / 'deliveries' / ('PKG-' + uuid.uuid4().hex)
            if target == 'seedance25':
                result = export_production_package(run, artifacts, out, bundle(run, state))
            else:
                result = export_target_package(run, artifacts, out, bundle(run, state), target=target)
            manifest_path = Path(result['package']) / '_校验/manifest.json'
            event(state, 'package', package_id=Path(result['package']).name, target=target, manifest_sha256=digest(manifest_path))
            return result
        require(format in (None, 'audit'), 'unknown package format')
        require(out is None, '--out applies only to external-production packages')
        pkg_id = 'PKG-' + uuid.uuid4().hex
        base = run / 'packages' / pkg_id
        files = []
        has_media = False
        for name, ref in state['artifacts'].items():
            data = artifact(run, state, name)
            if data.get('type') == 'media':
                has_media = True
                for row in data['items']:
                    source = inside(run, row['file'], True)
                    require(digest(source) == row['sha256'], f"media hash mismatch: {row['item']}")
                    dest = base / row['file']
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, dest)
                    require(digest(dest) == row['sha256'], 'package copy hash mismatch')
                    files.append({'artifact': name, 'item': row['item'], 'path': row['file'],
                                  'sha256': row['sha256'], 'size': dest.stat().st_size})
            source = inside(run, ref['path'], True)
            dest = base / (name + '.json')
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
            require(digest(dest) == ref['sha256'], 'package copy hash mismatch')
            files.append({'artifact': name, 'path': dest.name, 'sha256': digest(dest), 'size': dest.stat().st_size})
        limitations = (['Reference images generated via a host provider; no audio or video media yet.', 'Local actor IDs are audit labels, not authenticated identities.']
                       if has_media else
                       ['Text preproduction only; no generated media.', 'Local actor IDs are audit labels, not authenticated identities.'])
        manifest = {'delivery_level': state['delivery_level'], 'run_id': state['run_id'],
                    'files': files, 'enforcement_level': 'acceptance', 'limitations': limitations}
        write(base / 'manifest.json', manifest)
        event(state, 'package', package_id=pkg_id, manifest_sha256=digest(base / 'manifest.json'))
    return {'package': str(base.resolve()), 'manifest': manifest}


def prepare_media(run, task_id, source, prompt, model='codex-image', quality='standard'):
    """Helper for Codex image workers: normalize image to target PNG, write candidate.json, and verify it."""
    from .media import normalize_image
    run = Path(run)
    source = Path(source).resolve()
    require(text(prompt), 'prompt is required')
    state = read(run / 'checkpoint.json')
    integrity(run, state)
    workflow = standard(run, state)
    entry, task = task_load(run, state, task_id)
    require(entry['status'] in ('dispatched', 'running'), 'task is not active')
    require(task.get('artifact_type') == 'media_item' and task.get('fanout', {}).get('target_file'),
            'prepare-media applies only to media_item tasks')
    fit = task.get('production', {}).get('production', {}).get('image_fit', 'exact')
    dest = inside(run, task['fanout']['target_file'])
    info = normalize_image(source, dest, task['fanout']['size'], fit=fit)
    candidate = {
        'task_id': task_id,
        'type': 'media_item',
        'item': task['fanout']['item'],
        'file': task['fanout']['target_file'],
        'sha256': info['sha256'],
        'prompt': prompt,
        'model': model,
        'quality': quality,
        'source': 'codex_generated',
    }
    if state.get('version') == '0.2.0':
        candidate['schema_version'] = '0.2.0'
        refs = [r['reference_key'] for r in task['fanout'].get('reference_images', [])]
        if refs:
            candidate['reference_keys_used'] = refs
    if info.get('normalized'):
        candidate['original_dimensions'] = f"{info['original_width']}x{info['original_height']}"
        candidate['image_fit'] = fit
    write(Path(task['output_root']) / 'candidate.json', candidate)
    checked = verify_candidate(run, task_id)
    checked['media'] = info
    checked['file'] = candidate['file']
    return checked


def preflight(run):
    state = read(Path(run) / 'checkpoint.json')
    integrity(run, state)
    require(state.get('version') == '0.2.0', 'preflight requires v0.2 production configuration')
    from .production_runtime import bundle
    config = bundle(run, state)
    issues = []
    media_mode = config['production']['media_mode']
    provider_exec = config['provider'].get('execution_mode')
    if media_mode in ('generate', 'hybrid') and provider_exec != 'codex_native':
        issues.append('No automatic image provider adapter is registered; use import mode or codex-image provider.')
    if not config['provider']['supports_reference_images']:
        issues.append('Image workflow requires a provider/import route with reference-image support.')
    return {'status': 'blocked' if issues else 'ready', 'issues': issues,
            'media_mode': media_mode,
            'provider_execution_mode': provider_exec or ('import' if media_mode == 'import' else 'mock'),
            'image_fit': config['production'].get('image_fit', 'exact'),
            'workflow_preset': config['production'].get('workflow_preset', 'strict'),
            'platform_profile_status': config['platform']['status'],
            'platform_binding': 'pending', 'external_video_result': 'unverified',
            'generation_invoked': False}


def validate(run, scope='delivery'):
    require(scope == 'delivery', 'unknown validation scope')
    state = read(Path(run) / 'checkpoint.json')
    integrity(run, state)
    require(all(row['status'] == 'accepted' for row in state['stages'].values()), 'all stages must be accepted before delivery')
    result = audit(run)
    require(result['status'] == 'clean', 'run audit failed: ' + '; '.join(result['violations']))
    return {'status': 'ready_for_export', 'scope': scope, 'audit': result}


def verify_package(path):
    from .delivery_validation import MANIFEST_PATH, package_path, verify_package as verify
    from .target_validation import TARGET_SCHEMA, verify_target_package
    root = Path(path).absolute()
    if root.is_dir() and not root.is_symlink():
        try:
            manifest = read(package_path(root, MANIFEST_PATH))
        except (OSError, UnicodeError, ValueError):
            manifest = None
        if isinstance(manifest, dict) and manifest.get('schema_version') == TARGET_SCHEMA:
            return verify_target_package(root)
    return verify(root)


def auto_plan(run, auto_review=None):
    """Deterministically generate production_plan (and optionally mechanical review in standard preset)."""
    from .production_runtime import plan_from_inputs, bundle
    run = Path(run)
    state = read(run / 'checkpoint.json')
    integrity(run, state)
    require(state.get('version') == '0.2.0', 'auto-plan requires a v0.2 run')
    config = bundle(run, state)
    preset = config['production'].get('workflow_preset', 'strict')
    packet = dispatch(run, 'production_plan')
    task_id = packet['task_id']
    plan = plan_from_inputs(packet['inputs'], packet['production'])
    candidate = {**plan, 'schema_version': '0.2.0', 'task_id': task_id, 'type': 'production_plan'}
    write(Path(packet['output_root']) / 'candidate.json', candidate)
    result = complete(run, task_id, 'system:production_plan')
    do_review = (preset == 'standard') if auto_review is None else bool(auto_review)
    review_task_id = None
    if do_review:
        r_packet = dispatch(run, 'production_plan_review')
        review_task_id = r_packet['task_id']
        segments = r_packet['inputs']['production_plan']['items']
        coverage = [seg['id'] for seg in segments]
        review_cand = {
            'schema_version': '0.2.0',
            'task_id': review_task_id,
            'type': 'review',
            'target_sha256': r_packet['input_hashes']['production_plan'],
            'verdict': 'pass',
            'coverage': coverage,
            'issues': [],
            'criteria': [
                {'name': c, 'score': 3,
                 'evidence': f'Deterministic plan verification passed for {len(coverage)} segment(s) under {preset} preset.'}
                for c in r_packet['review_criteria']
            ],
        }
        write(Path(r_packet['output_root']) / 'candidate.json', review_cand)
        result = complete(run, review_task_id, 'system:plan_verifier')
    result['auto_plan'] = {'plan_task_id': task_id, 'review_task_id': review_task_id,
                           'segments': len(plan['segments']), 'boards': len(plan['boards'])}
    return result


def inherit_assets(run, from_run, keys=None):
    """Reuse accepted asset_media reference images from a previous episode/run via audited local import."""
    run_path, src_path = Path(run).resolve(), Path(from_run).resolve()
    require(run_path != src_path, 'source run must differ from target run')
    src_state = read(src_path / 'checkpoint.json')
    integrity(src_path, src_state)
    require('asset_media' in src_state['artifacts'], 'source run has no accepted asset_media')
    require(src_state['stages'].get('asset_media', {}).get('status') in ('accepted', 'quality_passed', 'submitted'),
            'source run asset_media is not ready to inherit')
    src_media = artifact(src_path, src_state, 'asset_media')
    available = {row.get('reference_key', row['item']): inside(src_path, row['file'], True)
                 for row in src_media.get('items', [])}
    st = status(run_path)
    pending = st.get('ready_items', {}).get('asset_media', [])
    require(pending, 'target run has no pending asset_media items ready to inherit')
    filter_set = set(keys) if keys else None
    if filter_set is not None:
        unknown = sorted(filter_set - set(pending))
        require(not unknown, 'requested keys are not pending in target run: ' + ', '.join(unknown))
    inherited, skipped = [], []
    for key in pending:
        if filter_set is not None and key not in filter_set:
            continue
        if key in available:
            res = import_media(run_path, key, available[key], stage='asset_media')
            inherited.append({'reference_key': key, 'source_file': str(available[key]),
                              'import_operation': res.get('import_operation')})
        else:
            skipped.append(key)
    out = status(run_path)
    out['inherited'] = inherited
    out['remaining_to_generate'] = skipped
    out['source_run'] = str(src_path)
    return out


def import_media(run, reference_key, file, stage='asset_media'):
    from .imports import import_media as execute
    return execute(run, reference_key, file, stage)


def import_input(run, kind, file):
    from .imports import import_input as execute
    return execute(run, kind, file)


def impact(run, reference_key):
    """Preview current consumers using the same algorithm as actual invalidation."""
    from copy import deepcopy
    from .dependency_index import invalidate_dependents
    state = read(Path(run) / 'checkpoint.json')
    integrity(run, state)
    require(state.get('version') == '0.2.0', 'impact requires v0.2')
    origin = next((key for key in ('asset_media', 'board_media')
                   if reference_key in state['stages'].get(key, {}).get('item_states', {})), None)
    require(origin is not None, 'reference has no registered media item')
    preview = deepcopy(state)
    workflow = standard(run, state)
    def reader(task_id):
        return read(inside(run, state['tasks'][task_id]['path'], True))
    affected = invalidate_dependents(preview, workflow, origin, {reference_key}, reader, descendants(workflow, origin)-{origin})
    return {'status': 'preview', 'reference_key': reference_key, 'origin': origin,
            'affected_items': affected, 'state_changed': False}


def next_tasks(run, limit=None):
    """Guide the Codex coordinator with the exact next dispatchable batch, concurrency limits, and worker prompts."""
    run_path = Path(run).resolve()
    state = read(run_path / 'checkpoint.json')
    integrity(run_path, state)
    workflow = standard(run_path, state)
    st = status(run_path)
    route = artifact(run_path, state, 'route')
    production = None
    media_mode = None
    max_concurrent = 2
    if state.get('version') == '0.2.0':
        from .production_runtime import bundle
        production = bundle(run_path, state)['production']
        media_mode = production['media_mode']
        max_concurrent = production.get('max_concurrent_media', 2)
    cap = limit if (limit is not None and limit > 0) else max_concurrent

    awaiting = [{'stage': k, 'reviews': next(r['reviews'] for r in workflow['stages'] if r['id'] == k),
                 'approve_command': f'python -m video_flow approve "{run_path}" {k} --actor USER --reason "<用户具体决定>"'}
                for k, v in st['stages'].items() if v['status'] == 'awaiting_approval']
    in_flight = []
    for row in workflow['stages']:
        entry = state['stages'][row['id']]
        if 'item_states' in entry:
            for item_id, cell in sorted(entry['item_states'].items()):
                if cell['status'] in ('dispatched', 'running'):
                    t = state['tasks'][cell['task_id']]
                    in_flight.append({'stage': row['id'], 'item': item_id, 'task_id': cell['task_id'],
                                      'status': cell['status'], 'agent_id': t.get('agent_id')})
        elif entry['status'] in ('dispatched', 'running'):
            t = state['tasks'][entry['task_id']]
            in_flight.append({'stage': row['id'], 'task_id': entry['task_id'],
                              'status': entry['status'], 'agent_id': t.get('agent_id')})

    in_flight_media = sum(1 for x in in_flight if x.get('item'))
    creative = creative_enabled(run_path, state)
    if creative:
        cap = min(cap, max_concurrent)
        in_flight_media = sum(x['stage'] == 'asset_media' for x in in_flight)
        text_slots = max(0, min(limit or 4, 4) - sum(x['stage'] == 'video_prompts' for x in in_flight))
    media_slots = max(0, cap - in_flight_media)
    dispatchable = []
    for row in ready_rows(workflow, state):
        if row.get('fanout'):
            queue = fanout_queue(run_path, state, row)
            cells = state['stages'][row['id']].get('item_states', {})
            is_media = row.get('item_artifact', 'media_item') == 'media_item'
            pending_items = [q for q in queue
                             if cells.get(q['item'], {}).get('status', 'pending') == 'pending'
                             and cells.get(q['item'], {}).get('attempts', 0) <= workflow['repair_limit']]
            batches = {}
            if creative and row['id'] == 'board_media':
                from .creative import board_batches, board_groups
                plan = artifact(run_path, state, 'production_plan')
                storyboard = artifact(run_path, state, 'storyboard')
                busy = {x['item'] for x in in_flight if x['stage'] == 'board_media'}
                media_slots = max(0, media_slots - sum(bool(busy.intersection(g)) for g in board_groups(plan, storyboard)))
                by_id = {q['item']: q for q in pending_items}
                groups = board_batches(plan, storyboard, cells, by_id, media_slots)
                take = [by_id[k] for group in groups for k in group]
                batches = {k: group for group in groups if len(group) == 4 for k in group}
            elif creative and not is_media:
                take = pending_items[:text_slots]
            else:
                take = pending_items[:media_slots] if is_media else pending_items[:cap]
            if is_media:
                media_slots = max(0, media_slots - len(take))
            for q in take:
                skill = row['fanout'].get('skill_by_kind', {}).get(q['kind'], row['skill'])
                entry_info = {
                    'stage': row['id'], 'item': q['item'], 'kind': q['kind'], 'role': row['role'],
                    'skill': skill, 'is_review': False,
                    'dispatch_command': f'python -m video_flow dispatch "{run_path}" {row["id"]} {q["item"]}',
                    'complete_command_template': f'python -m video_flow complete "{run_path}" <TASK_ID> --agent-id <AGENT_ID>',
                }
                if is_media and state.get('version') == '0.2.0':
                    entry_info['media_mode'] = media_mode
                    entry_info['import_command_hint'] = f'python -m video_flow import-media "{run_path}" --stage {row["id"]} --reference-key {q["item"]} --file <LOCAL_IMAGE>'
                    if media_mode == 'import':
                        entry_info['executor'] = 'import_only'
                    elif media_mode in ('generate', 'hybrid'):
                        entry_info['executor'] = 'codex_image_or_import'
                    else:
                        entry_info['executor'] = 'mock_fixture'
                else:
                    entry_info['executor'] = 'codex_subagent'
                if q['item'] in batches:
                    entry_info['native_quad'] = batches[q['item']]
                dispatchable.append(entry_info)
        else:
            skill = route['writer'] if row['skill'] == '$writer' else row['skill']
            info = {
                'stage': row['id'], 'role': row['role'], 'skill': skill,
                'is_review': bool(row.get('reviews')),
                'executor': 'codex_subagent',
                'dispatch_command': f'python -m video_flow dispatch "{run_path}" {row["id"]}',
                'complete_command_template': f'python -m video_flow complete "{run_path}" <TASK_ID> --agent-id <AGENT_ID>',
            }
            if row['id'] == 'production_plan' and state.get('version') == '0.2.0':
                info['auto_plan_command'] = f'python -m video_flow auto-plan "{run_path}"'
            dispatchable.append(info)

    all_accepted = all(v['status'] == 'accepted' for v in st['stages'].values())
    blocked = st.get('blocked', [])
    if all_accepted:
        action = 'ready_to_package'
    elif awaiting and not dispatchable:
        action = 'awaiting_approval'
    elif dispatchable:
        action = 'dispatch'
    elif in_flight:
        action = 'wait_in_flight'
    elif blocked:
        action = 'blocked'
    else:
        action = 'idle'

    return {
        'run': str(run_path), 'run_id': state['run_id'], 'action': action,
        'max_concurrent_media': cap, 'awaiting_approval': awaiting,
        'in_flight': in_flight, 'blocked': blocked, 'dispatchable': dispatchable,
        'preview_command': f'python -m video_flow preview "{run_path}"',
        'worker_prompt_template': (
            'Read the task packet at <PACKET_PATH> and its locked skill at <SKILL_PATH>. '
            'Use fresh context (fork_turns="none"). Write ONLY candidate.json (and target media file if media_item) '
            'under <OUTPUT_ROOT>, then run `python -m video_flow verify-candidate <RUN> <TASK_ID>` to self-check. '
            'Do NOT manually craft receipt.json or edit checkpoint.json.'
        ),
    }


def bindable_prompt(packet):
    return (f"Read task packet and its locked skill at {packet['skill_path']}. "
            f"Task ID {packet['task_id']}; write candidate.json under {packet['output_root']} "
            f"(and target PNG if media_item), then run `python -m video_flow verify-candidate` to self-check. "
            "Use fresh context, the supplied inputs and applicable skill reference sections. "
            "The coordinator will complete binding and receipt generation with your real agent ID. "
            "Return needs_input rather than invent facts. "
            "Do not submit, approve, modify checkpoint, or read unrelated run artifacts.")


PROTOCOL = {
    'title': 'Video Flow Codex 协调协议',
    'steps': [
        'init 创建 run（真实 run 置于仓库外）；支持 --mode codex（默认 Codex 生图+混合导入）、--mode production（仅导入）或 --mode text。',
        'next 查看下一步可执行批次与并发限额；按需 dispatch 就绪阶段（扇出阶段逐项 dispatch RUN STAGE ITEM）。',
        '以全新上下文 spawn Codex 子 Agent（fork_turns="none"）：只传任务包、docs/contracts.md、锁定技能；主 Agent 不自己创作产物。',
        '子 Agent 只需写 candidate.json（及目标 PNG），并运行 verify-candidate 自检；无需手工计算回执哈希。',
        '子 Agent 完成后主 Agent 一步执行 complete RUN TASK_ID --agent-id <真实ID>（自动 bind、算哈希写 receipt 并 submit）；评审必须用与全部作者不同的全新 Agent。',
        'revise 后按预算派修订轮（工作者只拿上一份评审）；耗尽预算即报告阻塞。',
        'awaiting_approval 时先用 preview 生成可视化审片看板，展示具体作品取得用户决定后 approve；automatic 模式仍保留独立质量评审。',
        '全部 accepted 后 package 导出交付包并运行 verify-package 复验；如实声明未执行的外部视频生成限制。',
    ],
    'prohibited': [
        '主 Agent 直接创作 candidate 或代替子 Agent 生成媒体。',
        '作者复用为评审、编造 agent_id、伪造或篡改回执。',
        '合并多个独立媒体item到一张图、向任务塞入无关镜头、修改锁定事实、绕过CLI直接改写checkpoint；v0.2允许计划内同一V片段含多个相关源镜。',
        '把合成测试通过宣称为创作质量，或宣称未执行的检查已执行。',
    ],
    'enforcement': 'acceptance',
}


def protocol():
    return dict(PROTOCOL)


def audit(run):
    """Forensic re-verification of a run: hashes, receipts, contract replay, role isolation, workdir hygiene.

    Acceptance-grade: detects misuse after the fact; it cannot prevent a full-privilege agent from tampering.
    """
    run = Path(run)
    violations = []
    checked = {'tasks': 0, 'stale_tasks': 0, 'artifacts': 0, 'media_files': 0}
    state = read(run / 'checkpoint.json')

    def flow_violation(label):
        violations.append(label)

    try:
        standard(run, state)
    except FlowError as exc:
        flow_violation(f'standard: {exc}')
    if state.get('story_source'):
        try:
            ref = state['story_source']
            require(digest(inside(run, ref['path'], True)) == ref['sha256'], 'imported story source changed')
        except (FlowError, OSError) as exc:
            flow_violation(f'story source: {exc}')
    for name, ref in state['artifacts'].items():
        checked['artifacts'] += 1
        try:
            data = artifact(run, state, name)
            if data.get('type') == 'media':
                for row in data['items']:
                    checked['media_files'] += 1
                    if digest(inside(run, row['file'], True)) != row['sha256']:
                        flow_violation(f"media file hash mismatch: {row['item']}")
        except FlowError as exc:
            flow_violation(f'artifact {name}: {exc}')
    try:
        verify_events(state)
    except FlowError as exc:
        flow_violation(f'events: {exc}')

    workflow = read(run / 'standard/workflow.json')
    rows = {x['id']: x for x in workflow['stages']}
    authors, reviewers = set(), set()
    for task_id, entry in state['tasks'].items():
        try:
            task = read(inside(run, entry['path'], True))
        except FlowError as exc:
            flow_violation(f'task {task_id}: {exc}')
            continue
        if entry['status'] == 'stale':
            checked['stale_tasks'] += 1
            continue
        checked['tasks'] += 1
        role = 'reviewer' if task.get('review_target') else 'author'
        (reviewers if role == 'reviewer' else authors).add(entry.get('agent_id'))
        base = run / 'work' / task_id
        try:
            require(digest(inside(run, entry['path'], True)) == entry['sha256'], 'packet hash mismatch')
            receipt = read(inside(run, entry['receipt_path'], True))
            require(digest(inside(run, entry['receipt_path'], True)) == entry['receipt_sha256'], 'receipt file hash mismatch')
            require(receipt.get('task_id') == task_id and receipt.get('agent_id') == entry['agent_id'], 'receipt actor/task mismatch')
            candidate = read(base / 'candidate.json')
            require(receipt.get('output_sha256') == digest(base / 'candidate.json'), 'candidate hash mismatch')
            require(receipt.get('input_hashes') == task['input_hashes'], 'receipt inputs mismatch')
            require(receipt.get('skill_sha256') == task['skill_sha256'], 'receipt skill mismatch')
            extra = sorted(p.name for p in base.iterdir() if p.name not in {'candidate.json', 'receipt.json'})
            require(not extra, f'unexpected files in work dir: {", ".join(extra)}')
            row = rows[task['stage']]
            if task.get('review_target'):
                target_name = task['review_target']
                ref = state['artifacts'].get(target_name)
                require(ref is not None, 'missing review target artifact')
                target = artifact(run, state, target_name)
                review_check(candidate, target, task['input_hashes'][target_name], row['criteria'])
                if current_protocol(workflow):
                    require(ref['sha256'] == task['input_hashes'][target_name], 'review targets an older aggregate revision')
                    review_v1_check(candidate, target, lambda r: digest(inside(run, r['file'], True)))
            elif row.get('fanout') and row.get('item_artifact', 'media_item') == 'media_item':
                if state.get('version') == '0.2.0':
                    from .production_runtime import accept_item
                    accept_item(candidate, task, run)
                else:
                    media_item_check(candidate)
                    require(candidate['file'] == task['fanout']['target_file'], 'candidate file mismatch')
                    require(digest(inside(run, candidate['file'], True)) == candidate['sha256'], 'media hash mismatch')
            elif row.get('fanout'):
                if state.get('version') == '0.2.0':
                    from .production_runtime import accept_item
                    accept_item(candidate, task, run)
                else:
                    video_prompt_check(candidate)
            else:
                if state.get('version') == '0.2.0':
                    from .production_runtime import check_artifact, bundle
                    check_artifact(candidate, row['artifact_type'], task['inputs'], bundle(run, state))
                else:
                    artifact_check(candidate, row['artifact_type'], task['inputs'])
        except FlowError as exc:
            flow_violation(f'task {task_id} ({role}): {exc}')
        except (OSError, KeyError, TypeError) as exc:
            flow_violation(f'task {task_id} ({role}): {exc}')
    crossing = reviewers & authors
    if crossing:
        flow_violation(f'role isolation: agent ids appear as both author and reviewer: {", ".join(sorted(crossing))}')

    return {'run': str(run.resolve()), 'run_id': state['run_id'], 'status': 'clean' if not violations else 'violations',
            'violations': violations, 'checked': checked}
