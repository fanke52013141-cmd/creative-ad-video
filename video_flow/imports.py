"""Explicit local import operations; never fabricate a spawned worker identity."""
from pathlib import Path
import shutil
import uuid
from .contracts import require
from .storage import read, write, digest, inside, transaction


def import_media(run, reference_key, file, stage='asset_media'):
    from . import engine
    from .media import normalize_image
    run, source = Path(run), Path(file).resolve()
    require(stage in ('asset_media', 'board_media'), 'unsupported import media stage')
    require(source.is_file(), 'import source file missing')
    original_sha = digest(source)
    try:
        with transaction(run) as state:
            engine.integrity(run, state)
            require(state.get('version') == '0.2.0', 'media import requires v0.2 run')
            workflow = engine.standard(run, state)
            cell = state['stages'][stage].get('item_states', {}).get(reference_key, {})
            if cell.get('status') == 'done':
                raise _ImportAlreadyCompleted(_existing_import(run, state, cell['task_id'], original_sha))
            reservation = _release_unused_reservation(run, state, stage, reference_key, cell)
            row = _ready_media_row(workflow, state, stage)
            packet = engine.dispatch_item(run, state, workflow, row, reference_key, executor_type='import')
            task_id = packet['task_id']
            actor = 'import:' + task_id
            destination = inside(run, packet['fanout']['target_file'])
            base = Path(packet['output_root'])
            try:
                fit = packet['fanout']['image_fit']
                require(not destination.exists(), 'target media file already exists')
                if fit == 'exact':
                    # Keep the supplied bytes; submit still checks PNG decoding and the dimensions.
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with source.open('rb') as src, destination.open('xb') as dst:
                        shutil.copyfileobj(src, dst)
                    info = {'sha256': digest(destination), 'normalized': False}
                else:
                    info = normalize_image(source, destination, packet['fanout']['size'], fit=fit)
                require(digest(source) == original_sha, 'import source changed while being read')
                candidate = {'schema_version': '0.2.0', 'task_id': task_id, 'type': 'media_item',
                             'item': reference_key, 'file': packet['fanout']['target_file'], 'sha256': info['sha256'],
                             'prompt': 'User supplied local image import; visual fidelity requires independent review.',
                             'source': 'imported', 'original_filename': source.name, 'original_sha256': original_sha}
                if info['normalized']:
                    candidate['original_dimensions'] = f"{info['original_width']}x{info['original_height']}"
                    candidate['image_fit'] = fit
                write(base / 'candidate.json', candidate)
                write(base / 'receipt.json', {'task_id': task_id, 'agent_id': actor, 'skill_sha256': packet['skill_sha256'],
                                             'input_hashes': packet['input_hashes'], 'output_sha256': digest(base / 'candidate.json')})
                entry, task = engine._bind_in_tx(run, state, task_id, actor)
                engine._submit_in_tx(run, state, workflow, entry, task)
                if reservation:
                    engine.event(state, 'replace_unstarted_media_reservation', stage=stage, item=reference_key,
                                 previous_task_id=reservation, task_id=task_id)
                operation = _import_operation(task_id, candidate, original_sha)
            except (OSError, ValueError):
                # Roll back the transaction, and remove only this new task's scratch outputs.
                shutil.rmtree(base, ignore_errors=True)
                shutil.rmtree(destination.parent, ignore_errors=True)
                (run / 'tasks' / f'{task_id}.json').unlink(missing_ok=True)
                raise
    except _ImportAlreadyCompleted as done:
        operation = done.operation  # Do not rewrite a checkpoint for a duplicate command.
    return {**engine.status(run), 'import_operation': operation}


def _ready_media_row(workflow, state, stage):
    from . import engine
    row = next((r for r in engine.ready_rows(workflow, state) if r['id'] == stage), None)
    require(row is not None and row.get('fanout') and row.get('item_artifact', 'media_item') == 'media_item',
            f'media stage not ready: {stage}')
    return row


def reserve_media_choice(run, stage, reference_key):
    """Reserve a native media slot that may be switched to import before the worker binds."""
    from . import engine
    from .production_runtime import bundle
    run = Path(run)
    with transaction(run) as state:
        engine.integrity(run, state)
        workflow = engine.standard(run, state)
        row = _ready_media_row(workflow, state, stage)
        config = bundle(run, state)
        require(config['production']['media_mode'] == 'hybrid' and config['provider'].get('execution_mode') == 'codex_native',
                'a media choice reservation requires the hybrid Codex-native profile')
        packet = engine.dispatch_item(run, state, workflow, row, reference_key)
        state['tasks'][packet['task_id']]['local_import_choice'] = True
        return packet


def _release_unused_reservation(run, state, stage, item, cell):
    from . import engine
    if cell.get('status', 'pending') == 'pending':
        return None
    require(cell['status'] == 'dispatched', 'media task already running or blocked; do not replace it with import')
    task_id = cell['task_id']
    entry, packet = engine.task_load(run, state, task_id)
    require(_is_import_choice(entry, packet) and packet['stage'] == stage and packet['fanout']['item'] == item,
            'media task is not an unstarted import-choice reservation; do not replace it with import')
    require(_no_work_outputs(run, packet),
            'media task already has work outputs; do not replace it with import')
    # Both this transition and the replacement dispatch share the same lock as bind/complete.
    entry['status'] = 'stale'
    cell.update(status='pending', task_id=None, attempts=cell['attempts'] - 1)
    return task_id


def _is_import_choice(entry, packet):
    return (entry.get('local_import_choice') is True and entry['status'] == 'dispatched'
            and entry['agent_id'] is None and packet.get('executor_type') == 'agent')


def _no_work_outputs(run, packet):
    work = Path(packet['output_root'])
    return (work.is_dir() and not any(work.iterdir())
            and not inside(run, packet['fanout']['target_file']).exists())


def can_offer_import_choice(run, entry, packet):
    """Read-only UI hint; import_media rechecks the reservation under the run lock."""
    return _is_import_choice(entry, packet) and _no_work_outputs(run, packet)


class _ImportAlreadyCompleted(Exception):
    def __init__(self, operation):
        self.operation = operation


def _existing_import(run, state, task_id, original_sha):
    from . import engine
    entry, packet = engine.task_load(run, state, task_id)
    require(packet.get('executor_type') == 'import' and entry['status'] == 'submitted',
            'media item already completed by a different source; use explicit item revision to replace it')
    base = Path(packet['output_root'])
    candidate = read(base / 'candidate.json')
    receipt_path = inside(run, entry['receipt_path'], True)
    require(digest(receipt_path) == entry['receipt_sha256'] and
            read(receipt_path)['output_sha256'] == digest(base / 'candidate.json'), 'existing import receipt no longer matches')
    prior_original = candidate.get('original_sha256')
    if prior_original is None and packet['fanout'].get('image_fit', 'exact') == 'exact':
        prior_original = candidate['sha256']  # Older exact imports kept the original bytes.
    require(prior_original == original_sha,
            'media item already imported from different or unverified bytes; use explicit item revision to replace it')
    require(digest(inside(run, candidate['file'], True)) == candidate['sha256'], 'existing import media hash mismatch')
    return _import_operation(task_id, candidate, original_sha, reused=True)


def _import_operation(task_id, candidate, original_sha, *, reused=False):
    return {'task_id': task_id, 'actor': 'import:' + task_id, 'source_sha256': original_sha,
            'file_sha256': candidate['sha256'], 'reused': reused}


def import_input(run, kind, file):
    """Register raw story for an actual writer to convert without changing its facts."""
    from . import engine
    require(kind == 'story', 'only raw story input is supported')
    run, source = Path(run), Path(file).resolve()
    require(source.is_file(), 'story import file missing')
    body = source.read_text(encoding='utf-8-sig')
    require(body.strip(), 'story import must be nonempty UTF-8 text')
    with transaction(run) as state:
        engine.integrity(run, state)
        require(state.get('version') == '0.2.0', 'story import requires v0.2 run')
        require(state['stages']['story']['status'] == 'pending' and not state['stages']['story']['attempts'], 'import story before first story dispatch; use a new run for changed facts')
        require('story_source' not in state, 'story source already registered; create a new run to replace it')
        rel = 'inputs/imported/' + uuid.uuid4().hex + '.txt'
        path = inside(run, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
        state['story_source'] = {'path': rel, 'sha256': digest(path), 'source_name': source.name}
        engine.event(state, 'import_input', kind=kind, sha256=digest(path))
    return {'status': 'registered', 'kind': kind, 'next_stage': 'story', 'independent_review_required': True}
