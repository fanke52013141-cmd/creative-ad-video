"""Scheduling units for fresh Codex runs. A board remains an independent receipt."""
from itertools import groupby
from pathlib import Path

from .storage import inside, digest
from .contracts import require


def board_groups(plan, storyboard):
    """Return ordered batches. A segment may cross a scene boundary."""
    shots = {s['id']: s for s in storyboard['items']}
    spans = {p['span_id']: shots[p['shot_id']]
             for seg in plan['segments'] for p in seg['source_spans']}

    def identity(board):
        shot = spans[board['panels'][0]['span_id']]
        return (shot['scene_id'], shot.get('continuity_group'),
                board['board_id'] if shot.get('independent_reason') or shot.get('high_detail') else None)

    groups = []
    for _, boards in groupby(plan['boards'], key=identity):
        items = [b['board_id'] for b in boards]
        for offset in range(0, len(items), 4):
            group = items[offset:offset+4]
            groups.extend([group] if len(group) == 4 else [[item] for item in group])
    return groups


def board_batches(plan, storyboard, cells, pending, cap):
    """Only the earliest unfinished batch of each continuous scene can start."""
    scene = {s['id']: s['scene_id'] for s in storyboard['items']}
    spans = {p['span_id']: scene[p['shot_id']]
             for seg in plan['segments'] for p in seg['source_spans']}
    scenes = {b['board_id']: spans[b['panels'][0]['span_id']] for b in plan['boards']}
    offered = set(pending)
    batches, occupied = [], set()
    for group in board_groups(plan, storyboard):
        key = scenes[group[0]]
        remaining = [k for k in group if cells.get(k, {}).get('status') != 'done']
        if not remaining or key in occupied:
            continue
        occupied.add(key)
        if not set(remaining) <= offered:
            continue
        if len(remaining) == 4 and not any(cells.get(k, {}).get('attempts') for k in remaining):
            batches.append(remaining)
        else:
            batches.append(remaining[:1])
    return batches[:cap]


def edit_reference(run, packet, previous):
    """Only the targeted revision sees the previous pixels."""
    if not previous or not previous.get('file'):
        return
    path = inside(run, previous['file'], True)
    require(digest(path) == previous['sha256'], 'previous board image changed')
    packet['edit_source'] = {'absolute_path': str(path), 'sha256': previous['sha256']}


def _plan(run, state):
    from .engine import artifact
    from .review_flow import build_review_plan
    return build_review_plan(artifact(run, state, 'story'), brief=artifact(run, state, 'brief'),
                             route=artifact(run, state, 'route'))


def _folder(run, state):
    return Path(run) / 'reviews' / state['artifacts']['story']['sha256']


def review_directive(run, state, limit=None):
    from .storage import write
    folder = _folder(run, state)
    cards = []
    for packet in _plan(run, state)['packets']:
        role = packet['role']
        if (folder / f'{role}.json').relative_to(run).as_posix() in state.get('panel_reports', {}):
            continue
        path, draft = folder / f'{role}.packet.json', folder / f'{role}.draft.json'
        write(path, packet)
        cards.append(dict(task_id=packet['review_id'], stage='script_panel', role=role,
                          packet_path=str(path), is_review=True,
                          spawn_args=dict(fork_turns='none', prompt=(
                              f'你是独立评审 {role}。只读 {path}，不可读取其他材料。按 output_contract 写 {draft}。'
                              '评分为整数0至4，逐项写具体场次证据。另填 verdict 为 pass 或 revise。'
                              '低于3分或有P0/P1须 revise。无问题时 findings 为空数组。'
                              '若有 required_observations，以其为键写 audience_observations 对象，按观众实际理解复述。')),
                          complete_command_after_finish=(
                              f'python -m video_flow.creative record "{run}" {role} --agent-id <ACTUAL_SUBAGENT_ID>')))
    if cards:
        return dict(directive='SPAWN_SUBAGENTS', stop_for_user=False, active_run=str(run),
                    tasks=cards[:limit or 4], forbidden_now=['只派发未启动的角色，等本批返回后逐一登记真实 ID。'])
    return None


def record_review(run, role, agent_id):
    from . import engine
    from .review_flow import validate_role_review
    from .storage import transaction, read, write
    with transaction(run) as state:
        engine.integrity(run, state)
        plan = _plan(run, state)
        require(role in plan['roles'], 'unknown reviewer role')
        packet = next(p for p in plan['packets'] if p['role'] == role)
        folder = _folder(run, state)
        path = folder / f'{role}.json'
        require(path.relative_to(run).as_posix() not in state.get('panel_reports', {}), 'role already registered')
        authors, reviewers = engine.task_roles(run, state)
        require(agent_id not in authors | reviewers, 'panel requires a fresh reviewer')
        require(agent_id not in [read(folder / f'{k}.json')['reviewer_id'] for k in plan['roles']
                                 if (folder / f'{k}.json').is_file()], 'duplicate reviewer')
        review = read(folder / f'{role}.draft.json')
        review['reviewer_id'] = agent_id
        validate_role_review(review, packet)
        write(path, review)
        state.setdefault('panel_reports', {})[path.relative_to(run).as_posix()] = digest(path)
        engine.event(state, 'panel_review', role=role, agent_id=agent_id, sha256=digest(path))


def verified_summary(run, state):
    from .review_flow import aggregate_reviews
    from .storage import read
    plan = _plan(run, state)
    reports = []
    for role in plan['roles']:
        path = _folder(run, state) / f'{role}.json'
        require(path.is_file() and state.get('panel_reports', {}).get(path.relative_to(run).as_posix()) == digest(path),
                'independent reviews missing or changed; run drive')
        reports.append(read(path))
    return aggregate_reviews(plan, reports)


def combine_cards(run, cards):
    from .engine import artifact
    from .storage import read
    boards = {c['item']: c for c in cards if c['stage'] == 'board_media'}
    if len(boards) < 4:
        return cards
    state = read(run / 'checkpoint.json')
    groups = board_groups(artifact(run, state, 'production_plan'), artifact(run, state, 'storyboard'))
    for group in groups:
        if len(group) != 4 or not set(group) <= boards.keys():
            continue
        batch = [boards[k] for k in group]
        if len({c.get('agent_id') for c in batch}) > 1:
            continue
        if any(read(c['packet_path'])['fanout']['revision'] != 1 for c in batch):
            continue
        ids = ' '.join(c['task_id'] for c in batch)
        paths = ', '.join(c['packet_path'] for c in batch)
        cmd = f'python -m video_flow.creative'
        args = f'"{run}" {ids} --agent-id <ACTUAL_SUBAGENT_ID>'
        card = dict(stage='board_media', role='native_quad', item=group, task_id=batch[0]['task_id'],
                    is_review=False, task_ids=ids.split(), native_quad=True,
                    agent_id=batch[0].get('agent_id'), status=batch[0].get('status','dispatched'),
                    spawn_args=dict(fork_turns='none', prompt=(
                        f'只读四个独立首帧任务包，按顺序 {paths}。这是原生四宫格批次。先用真实ID执行 {cmd} bind "{run}" {ids} --agent-id <实际ID>。'
                        '绑定失败不得生成。以原生四宫格批次指令为准，单图限制只适用于拆分后的交付。仅调用一次图片生成，按左上、右上、左下、右下生成2×2等分无边框四格。'
                        '每格保持任务画幅和独立起态，传入去重后的 reference_images 和锁定风格，遵循 continuity。'
                        '目检无串格、无文字、动作连续后执行 '
                        f'{cmd} prepare {args} --source "<原图路径>" --prompt "<实际提示词>"，替换全部占位符。')),
                    complete_command_after_finish=f'{cmd} finish {args}',
                    single_frame_fallback=batch)
        cards = [c for c in cards if c not in batch] + [card]
    return cards


def quad_operation(action, run, ids, agent_id, source=None, prompt=None):
    from . import engine
    from .storage import transaction
    from .native_quad import split
    with transaction(run) as state:
        engine.integrity(run, state)
        tasks = [engine.task_load(run, state, k) for k in ids]
        require(len(tasks) == 4 and all(t['stage'] == 'board_media' and t['fanout']['revision'] == 1
                                       for _, t in tasks), 'expected four original board tasks')
        groups = board_groups(engine.artifact(run, state, 'production_plan'), engine.artifact(run, state, 'storyboard'))
        require([t['fanout']['item'] for _, t in tasks] in groups, 'wrong board order or grouping')
        if action == 'bind':
            for k in ids:
                engine._bind_in_tx(run, state, k, agent_id)
            return
        require(all(e['status'] == 'running' and e['agent_id'] == agent_id for e, _ in tasks),
                'batch must be bound to the same agent')
        if action == 'finish':
            workflow = engine.standard(run, state)
            for entry, packet in tasks:
                engine._submit_in_tx(run, state, workflow, entry, packet, auto_receipt=True)
            return
        require(source and prompt, 'source and prompt required')
        folder = run / 'quad' / ids[0]
        shots = [dict(shot_id=t['fanout']['item'], scene_id=t['inputs']['storyboard']['items'][0]['scene_id'])
                 for _, t in tasks]
        manifest = split(source, folder, 'board', shots)
        for k, cell in zip(ids, manifest['cells']):
            engine.prepare_media(run, k, folder / cell['file'], prompt)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['record', 'bind', 'prepare', 'finish'])
    parser.add_argument('run', type=Path)
    parser.add_argument('ids', nargs='+')
    parser.add_argument('--agent-id', required=True)
    parser.add_argument('--source')
    parser.add_argument('--prompt')
    args = parser.parse_args()
    if args.action == 'record':
        record_review(args.run.resolve(), args.ids[0], args.agent_id)
    else:
        quad_operation(args.action, args.run.resolve(), args.ids, args.agent_id, args.source, args.prompt)
    print('{"status":"ok"}')
