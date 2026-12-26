"""Versioned art-style intake, preview, and locking for creative-flow v2 runs.

This module deliberately records image generation as bounded task cards.  It never
pretends that a preview was generated until ``record_preview`` has registered the
actual image file supplied by a visual subagent.
"""
from __future__ import annotations

from PIL import Image
from html import escape
from pathlib import Path
import mimetypes
import shutil

from .contracts import FlowError, require, text
from .storage import digest, read, write, inside, transaction


STYLE_STATE = 'style/style_state.json'
INTAKE = 'inputs/style_intake.json'
LOCK = 'inputs/style_lock.json'
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp'}


def check_image(path):
    require(path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES, f'invalid style image: {path}')
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError, SyntaxError) as exc:
        raise FlowError(f'invalid image: {path}') from exc


def _run_path(run):
    path = Path(run).resolve()
    require((path / 'checkpoint.json').is_file(), f'run not initialized: {path}')
    return path


def _source_kind(style_text, references):
    return 'mixed' if style_text and references else 'text' if style_text else 'image' if references else 'none'


def _register(run, name, relative):
    """Register a sidecar input as an immutable, hash-checked run artifact."""
    run = _run_path(run)
    actual = inside(run, relative, True)
    with transaction(run) as state:
        state['artifacts'][name] = {'path': relative, 'sha256': digest(actual), 'revision': 1}


def _update_registered(run, name, relative):
    run = _run_path(run)
    actual = inside(run, relative, True)
    with transaction(run) as state:
        previous = state['artifacts'].get(name)
        state['artifacts'][name] = {
            'path': relative, 'sha256': digest(actual),
            'revision': (previous or {}).get('revision', 0) + 1,
        }


def _load_state(run):
    run = _run_path(run)
    path = run / STYLE_STATE
    require(path.is_file(), 'style intake has not been initialized')
    from .engine import artifact
    return artifact(run, read(run / 'checkpoint.json'), 'style_flow')


def _save_state(run, value):
    run = _run_path(run)
    write(run / STYLE_STATE, value)
    _update_registered(run, 'style_flow', STYLE_STATE)


def initialize_style(run, *, style_text=None, reference_images=(), creative_flow=True):
    """Create the sidecar intake. References are copied into the run for replay."""
    run = _run_path(run)
    checkpoint = read(run / 'checkpoint.json')
    require(read(run / 'inputs/brief.json').get('creative_flow_version') == 2,
            'style intake requires creative flow v2')
    require('style_lock' not in checkpoint['artifacts'], 'already locked; invalidate style first')
    require(type(creative_flow) is bool, 'creative_flow must be boolean')
    style_text = (style_text or '').strip()
    references = []
    reference_dir = run / 'inputs/style_references'
    for raw in reference_images or ():
        check_image(Path(raw))
    for index, raw in enumerate(reference_images or (), 1):
        source = Path(raw).resolve()
        require(source.is_file() and source.suffix.lower() in IMAGE_SUFFIXES,
                f'unsupported style reference image: {source}')
        target = reference_dir / f'{index:02d}{source.suffix.lower()}'
        reference_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        references.append({
            'id': f'STYLE_REF_{index:02d}',
            'path': str(target.relative_to(run).as_posix()),
            'sha256': digest(target),
            'mime_type': mimetypes.guess_type(target.name)[0] or 'application/octet-stream',
            'use': 'style_only',
        })
    intake = {
        'schema_version': '1.0', 'type': 'style_intake', 'creative_flow': creative_flow,
        'source_kind': _source_kind(style_text, references), 'style_text': style_text,
        'references': references,
        'instruction': ('Use the supplied image only for visual treatment unless the user explicitly '
                        'binds it as a character, product, or scene reference.'),
    }
    write(run / INTAKE, intake)
    _register(run, 'style_intake', INTAKE)
    state = {
        'schema_version': '1.0', 'type': 'style_flow', 'status': 'analysis_pending',
        'source_kind': intake['source_kind'], 'analysis': None, 'proposals': [], 'lock': None,
    }
    write(run / STYLE_STATE, state)
    _register(run, 'style_flow', STYLE_STATE)
    return intake


def submit_analysis(run, analysis):
    """Record art-director analysis without treating an unreviewed description as locked."""
    require(isinstance(analysis, dict), 'analysis must be an object')
    require(text(analysis.get('test_scene')), 'define a common test_scene')
    require(text(analysis.get('style_summary')), 'analysis requires style_summary')
    require(text(analysis.get('positive_prompt')), 'analysis requires positive_prompt')
    require(isinstance(analysis.get('negative_prompt'), str), 'analysis requires negative_prompt')
    state = _load_state(run)
    require(state['status'] == 'analysis_pending', 'style analysis is not pending')
    state['analysis'] = analysis
    state['status'] = 'proposals_pending' if state['source_kind'] == 'none' else 'previews_pending'
    _save_state(run, state)
    return state


def submit_proposals(run, proposals):
    """Accept five art-director proposals derived from the actual brief, never a preset list."""
    state = _load_state(run)
    require(state['status'] == 'proposals_pending', 'style proposals are not pending')
    require(isinstance(proposals, list) and len(proposals) == 5, 'exactly five style proposals are required')
    rows, names = [], set()
    for index, row in enumerate(proposals, 1):
        require(isinstance(row, dict), 'style proposal must be an object')
        name = str(row.get('name') or '').strip()
        require(text(name) and name not in names, 'proposal names must be nonempty and unique')
        names.add(name)
        for field in ('rationale', 'positive_prompt', 'negative_prompt'):
            require(text(row.get(field)), f'proposal requires {field}')
        rows.append({
            'id': f'STYLE_OPTION_{index:02d}', 'name': name.strip(),
            'rationale': row['rationale'].strip(), 'positive_prompt': row['positive_prompt'].strip(),
            'negative_prompt': row['negative_prompt'].strip(), 'preview': None,
        })
    require(len({x['positive_prompt'] for x in rows}) == 5, 'style directions must be distinct')
    state['proposals'] = rows
    state['status'] = 'previews_pending'
    _save_state(run, state)
    return state


def _preview_task(run, option, *, test_scene):
    run = _run_path(run)
    preview_dir = run / 'style/previews'
    preview_dir.mkdir(parents=True, exist_ok=True)
    refs = [str(inside(run, i['path'], True)) for i in read(run / INTAKE)['references']]
    if option.get('base_preview'):
        refs.append(str(inside(run, option['base_preview']['path'], True)))
    preview_path = run / 'style/previews' / f"{option['id']}.png"
    return {
        'task_id': f"STYLE-PREVIEW-{option['id']}", 'stage': 'style_preview', 'item': option['id'],
        'role': 'style-preview-generator', 'fork_turns': 'none',
        'output_file': str(preview_path),
        'complete_command_after_finish': f'python -m video_flow style-record-preview "{run}" {option["id"]} --file "{preview_path}"',
        'spawn_args': {'fork_turns': 'none', 'prompt': (
            '你是独立风格样片生成子 Agent。仅读取艺术风格任务卡中给定的单一选项。'
            '用指定的统一测试场景生成一张真实样片，不能加文字、拼贴、分格或水印。'
            f'风格正向提示词：{option["positive_prompt"]}\n'
            f'排除项：{option["negative_prompt"]}\n'
            f'统一测试场景：{test_scene}\n'
            f'有参考图时必须传入（仅风格，不复制主体）：{refs}。将原图保存到 {preview_path}，不要修改其他文件。') },
    }


def record_preview(run, option_id, file):
    state = _load_state(run)
    require(state['status'] == 'previews_pending', 'style previews are not pending')
    if state['source_kind'] != 'none' and not state['proposals']:
        analysis = state['analysis']
        state['proposals'] = [{
            'id': 'STYLE_OPTION_01', 'name': '用户提供的风格',
            'rationale': analysis['style_summary'], 'positive_prompt': analysis['positive_prompt'],
            'negative_prompt': analysis['negative_prompt'], 'preview': None,
        }]
    option = next((x for x in state['proposals'] if x['id'] == option_id), None)
    require(option is not None, f'unknown style option: {option_id}')
    require(not option.get('preview'), 'preview already recorded')
    source = Path(file).resolve()
    check_image(source)
    require(not any((o.get('preview') or {}).get('sha256') == digest(source) for o in state['proposals']),
            'each style needs a different preview')
    require(source.is_file() and source.suffix.lower() in IMAGE_SUFFIXES, 'preview must be a supported image file')
    run = _run_path(run)
    target = run / 'style/previews' / f'{option_id}{source.suffix.lower()}'
    target.parent.mkdir(parents=True, exist_ok=True)
    if source != target:
        shutil.copyfile(source, target)
    option['preview'] = {'path': str(target.relative_to(run).as_posix()), 'sha256': digest(target)}
    if state['proposals'] and all(x.get('preview') for x in state['proposals']):
        state['status'] = 'awaiting_selection'
    _save_state(run, state)
    return state


def _selection_page(run, state):
    run = _run_path(run)
    cards = []
    for item in state['proposals']:
        preview = item.get('preview') or {}
        image = escape('../' + preview['path']) if preview else ''
        visual = f'<img src="{image}" alt="{escape(item["name"])}">' if image else '<div class="pending">样片待生成</div>'
        cards.append(f'<article><h2>{escape(item["id"])} · {escape(item["name"])}</h2>{visual}'
                     f'<p>{escape(item["rationale"])}</p><details><summary>制作提示词</summary><pre>{escape(item["positive_prompt"])}</pre></details></article>')
    html = '''<!doctype html><meta charset="utf-8"><title>艺术风格选择</title><style>
body{font-family:system-ui,"Microsoft YaHei",sans-serif;max-width:1300px;margin:32px auto;background:#f5f7f8;color:#152c40}header{padding:18px 24px;background:#163449;color:#fff}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:18px;padding:20px}article{background:#fff;padding:16px;border-radius:12px;box-shadow:0 2px 10px #0001}img{width:100%;max-height:65vh;object-fit:contain}.pending{height:190px;display:grid;place-items:center;background:#e5ecee;color:#58717b}pre{white-space:pre-wrap}</style>''' + '<header><h1>艺术风格选择</h1><p>所有样片使用相同测试场景。选择一个方案，或说明需要融合和调整的部分。</p></header><main>' + ''.join(cards) + '</main>'
    output = run / 'style/style_selection.html'
    output.write_text(html, encoding='utf-8')
    return str(output)


def style_directive(run, state=None):
    """Return a drive-compatible directive. This does not mutate workflow stages."""
    run = _run_path(run)
    value = _load_state(run)
    from .engine import artifact
    intake = artifact(run, state or read(run / 'checkpoint.json'), 'style_intake')
    for ref in intake['references']:
        require(digest(inside(run, ref['path'], True)) == ref['sha256'], 'style input image changed')
    if value['status'] in ('analysis_pending', 'proposals_pending'):
        ref = (state or read(run / 'checkpoint.json'))['artifacts'].get('story')
        require(ref, 'story required for art direction')
        story = inside(run, ref['path'], True)
    if value['status'] == 'analysis_pending':
        return {
            'directive': 'STYLE_ANALYSIS_REQUIRED', 'stop_for_user': False,
            'style_intake': intake,
            'spawn_args': {'fork_turns': 'none', 'prompt': (
                '你是独立艺术总监。仅读取指定 run 的 inputs/brief.json 与 inputs/style_intake.json。'
                '将用户文字和图像参考转写为可执行风格说明，图像默认只继承光影、色彩、材质与构图气质。'
                '参考已审剧本，未提供风格时忽略默认路由的 realism，先定义具体统一样片场景、动作、画幅和构图。'
                f'剧本路径 {story}。输出 JSON，必须含 test_scene、style_summary、positive_prompt、negative_prompt、palette、lighting、material、camera、forbidden。'
                f'然后运行 `python -m video_flow style-submit-analysis "{run}" --file "<你的JSON文件>"`。')},
        }
    if value['status'] == 'proposals_pending':
        return {
            'directive': 'STYLE_PROPOSALS_REQUIRED', 'stop_for_user': False,
            'spawn_args': {'fork_turns': 'none', 'prompt': (
                '你是独立艺术总监。读取 inputs/brief.json 和 style/style_state.json 内 analysis。'
                f'剧本路径 {story}。根据项目主题、受众、目标和制作可行性提出五个视觉差异明显的风格方向。'
                '不能复用预设风格清单，也不能使用在世艺术家名称。每项必须含 name、rationale、positive_prompt、negative_prompt。'
                f'将包含五项的 JSON 数组保存后运行 `python -m video_flow style-submit-proposals "{run}" --file "<你的JSON文件>"`。')},
        }
    if value['status'] == 'previews_pending':
        test_scene = value['analysis']['test_scene']
        if not value['proposals']:
            analysis = value['analysis']
            temporary = {'id': 'STYLE_OPTION_01', 'name': '用户提供的风格', 'rationale': analysis['style_summary'],
                         'positive_prompt': analysis['positive_prompt'], 'negative_prompt': analysis['negative_prompt'], 'preview': None}
            return {'directive': 'STYLE_PREVIEW_REQUIRED', 'stop_for_user': False,
                    'preview_tasks': [_preview_task(run, temporary, test_scene=test_scene)]}
        return {'directive': 'STYLE_PREVIEWS_REQUIRED', 'stop_for_user': False,
                'preview_tasks': [_preview_task(run, option, test_scene=test_scene) for option in value['proposals'] if not option.get('preview')]}
    if value['status'] == 'awaiting_selection':
        board = _selection_page(run, value)
        return {'directive': 'STOP_FOR_STYLE_SELECTION', 'stop_for_user': True, 'style_selection_html': board,
                'style_options': [{'id': x['id'], 'name': x['name'], 'rationale': x['rationale']} for x in value['proposals']],
                'lock_command': f'python -m video_flow style-lock "{run}" <STYLE_OPTION_ID>',
                'user_message_guide': {'ask_user': '请选择一个风格编号，或说明需要组合哪些选项及调整哪些视觉属性。'}}
    if value['status'] == 'locked':
        return {'directive': 'STYLE_LOCKED', 'stop_for_user': False, 'style_lock': value['lock']}
    raise FlowError(f'unknown style flow status: {value["status"]}')


def lock_style(run, selection, *, adjustments=None):
    state = _load_state(run)
    require(state['status'] == 'awaiting_selection', 'style selection is not ready for locking')
    chosen = next((x for x in state['proposals'] if x['id'] == selection), None)
    require(chosen is not None and chosen.get('preview'), 'selection must name a generated style option')
    adjustments = (adjustments or '').strip()
    if adjustments:
        revised = dict(chosen, id=f'STYLE_OPTION_{len(state["proposals"])+1:02d}',
                       name=chosen['name'] + ' · 调整版', preview=None, base_preview=chosen['preview'], adjustments=adjustments,
                       positive_prompt=chosen['positive_prompt'] + '。优先遵循用户调整：' + adjustments)
        state['proposals'].append(revised)
        state['status'] = 'previews_pending'
        _save_state(run, state)
        return {'status': 'preview_required', 'option': revised['id']}
    lock = {
        'schema_version': '1.0', 'type': 'style_lock', 'id': 'STYLE-001', 'version': 1,
        'source_kind': state['source_kind'], 'selection': selection, 'name': chosen['name'],
        'style_summary': chosen['rationale'], 'positive_prompt': chosen['positive_prompt'],
        'negative_prompt': chosen['negative_prompt'], 'approved_preview': chosen['preview'],
        'reference_images': read(_run_path(run) / INTAKE)['references'], 'adjustments': chosen.get('adjustments', ''),
        'status': 'approved', 'analysis': state['analysis'],
    }
    run = _run_path(run)
    for ref in [lock['approved_preview'], *lock['reference_images']]:
        require(digest(inside(run, ref['path'], True)) == ref['sha256'], 'style image changed')
    write(run / LOCK, lock)
    _register(run, 'style_lock', LOCK)
    state['lock'] = lock
    state['status'] = 'locked'
    _save_state(run, state)
    page = run / 'style/style_board.html'
    page.write_text('<meta charset="utf-8"><title>已锁定风格</title><main style="max-width:880px;margin:auto;font:18px/1.7 system-ui">'
                    + '<h1>' + escape(lock['name']) + '</h1><img style="max-width:100%" src="../'
                    + escape(chosen['preview']['path']) + '">'
                    + ''.join('<h3>' + label + '</h3><p>' + escape(lock[k]) + '</p>' for k,label in
                              [('style_summary','选择依据'),('positive_prompt','视觉规范'),('negative_prompt','排除项'),('adjustments','用户调整')])
                    + '</main>', encoding='utf-8')
    return dict(lock, style_board_html=str(page))
