"""Optional parallel concept exploration before a single writer starts."""
from .contracts import require, text
from .storage import read, write, transaction, digest

DIRECTIONS = {'story': '人物处境与情绪变化', 'visual': '视觉概念与画面记忆点', 'subject': '产品特性或主题机制'}
FIELDS = ('name', 'concept', 'hook', 'emotional_change', 'subject_role', 'ending', 'difficulty')


def proposal(run, key):
    value = read(run / 'concepts' / f'{key}.json')
    require(isinstance(value, dict) and all(text(value.get(k)) for k in FIELDS), 'incomplete concept')
    return {k: value[k] for k in FIELDS}


def directive(run, limit):
    cards, ready = [], {}
    folder = run / 'concepts'
    folder.mkdir(exist_ok=True)
    for key, label in DIRECTIONS.items():
        dest = folder / f'{key}.json'
        if dest.exists():
            ready[key] = proposal(run, key)
            continue
        cards.append(dict(task_id='concept-' + key, stage='concept', role=key, is_review=False,
                          spawn_args=dict(fork_turns='none', prompt=(
                              f'只读 {run / "inputs/brief.json"}。从{label}提出一个创意方向，禁止写完整剧本。'
                              f'保存 JSON 到 {dest}。这些键均须为非空中文字符串：{", ".join(FIELDS)}。')),
                          complete_command_after_finish='python -m video_flow drive --no-auto-dispatch'))
    if cards:
        return dict(directive='SPAWN_SUBAGENTS', stop_for_user=False, tasks=cards[:limit or 3],
                    active_run=str(run), forbidden_now=['不得重复启动同一创意方向。'])
    return dict(directive='STOP_FOR_CONCEPT_SELECTION', stop_for_user=True, options=ready, active_run=str(run),
                select_command=f'python -m video_flow concept-select "{run}" <story|visual|subject>',
                user_message_guide={'ask_user':'对比三个方案并给出推荐理由，请用户选择创意方向。'})


def select(run, key):
    from . import engine
    with transaction(run) as state:
        engine.integrity(run, state)
        require(engine.artifact(run, state, 'brief').get('explore_ideas') and key in DIRECTIONS,
                'invalid concept selection')
        require(state['stages']['story']['status'] == 'pending' and 'concept' not in state['artifacts'],
                'concept already selected')
        options = {k: proposal(run, k) for k in DIRECTIONS}
        file = run / 'inputs/concept.json'
        write(file, options[key])
        state['artifacts']['concept'] = dict(path='inputs/concept.json', sha256=digest(file), revision=1)
        engine.event(state, 'select_concept', selected=key)
    return dict(status='ok', selected=key)
