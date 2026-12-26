"""State-machine driver (`drive`), active-run pointer, zero-friction `init-brief`, and anti-freelancing guard.

Inverts control so Python owns the workflow state and injects just-in-time directives
and `forbidden_now` guardrails into the latest tool output on every Codex turn.
"""
from __future__ import annotations

from pathlib import Path
from .contracts import FlowError, require, text, brief_check
from .storage import read

ACTIVE_RUN_FILENAME = '.video_flow_active_run'

ALLOWED_ROOT_MD = {'README.md', 'AGENTS.md', 'CHANGELOG.md'}
ALLOWED_ROOT_TXT = {'requirements.txt'}
MEDIA_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.mp4', '.mov', '.mkv', '.mp3', '.wav'}
FORBIDDEN_ROOT_DIRS = {'outputs', 'renders', 'story_outputs', 'generated'}


def active_run_file(root) -> Path:
    return Path(root).resolve() / ACTIVE_RUN_FILENAME


def set_active_run(run, *, root=None) -> str:
    from . import engine
    base = Path(root).resolve() if root is not None else engine.ROOT
    target = Path(run).resolve()
    require((target / 'checkpoint.json').is_file(), f'not a valid run directory (missing checkpoint.json): {target}')
    active_run_file(base).write_text(str(target) + '\n', encoding='utf-8')
    return str(target)


def get_active_run(*, root=None) -> Path | None:
    from . import engine
    base = Path(root).resolve() if root is not None else engine.ROOT
    pointer = active_run_file(base)
    if not pointer.is_file():
        return None
    raw = pointer.read_text(encoding='utf-8').strip()
    if not raw:
        return None
    candidate = Path(raw)
    if (candidate / 'checkpoint.json').is_file():
        return candidate
    return None


def workspace_hygiene_check(root) -> list[str]:
    """Detect rogue main-agent freelance creation artifacts written directly into repo root."""
    root = Path(root).resolve()
    violations = []
    if not root.is_dir():
        return violations
    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        name = item.name
        if name.startswith('.'):
            continue
        if item.is_file():
            suffix = item.suffix.lower()
            if name == 'checkpoint.json':
                violations.append(f'仓库根目录禁止直接创建运行时文件: {name}')
            elif suffix in MEDIA_EXTENSIONS:
                violations.append(f'仓库根目录发现未登记媒体文件（疑似主Agent越轨生图/保存）: {name}')
            elif suffix == '.md' and name not in ALLOWED_ROOT_MD:
                violations.append(f'仓库根目录发现散装 Markdown 文档（疑似主Agent越轨写剧本/分镜）: {name}')
            elif suffix == '.txt' and name not in ALLOWED_ROOT_TXT:
                violations.append(f'仓库根目录发现散装文本文件（疑似主Agent越轨写提示词/脚本）: {name}')
        elif item.is_dir() and name in FORBIDDEN_ROOT_DIRS:
            files = [p for p in item.rglob('*') if p.is_file() and p.name != '.gitkeep']
            if files:
                violations.append(f'仓库根目录 {name}/ 下存在 {len(files)} 个未登记产物文件，真实创作必须置于仓库外 run 目录')
    return violations


def _build_worker_prompt(run_path: Path, packet: dict) -> str:
    task_id = packet['task_id']
    stage = packet['stage']
    role = packet['role']
    packet_path = str((run_path / 'tasks' / f'{task_id}.json').resolve())
    template_path = packet.get('template_path') or str((run_path / 'tasks' / f'{task_id}.template.json').resolve())
    skill_path = packet['skill_path']
    cand_path = str((Path(packet['output_root']) / 'candidate.json').resolve())
    verify_cmd = f'python -m video_flow verify-candidate "{run_path}" {task_id}'

    if packet.get('review_target'):
        media_note = ''
        if packet.get('review_protocol') == 'item-evidence-v1' and packet['inputs'][packet['review_target']].get('type') == 'media':
            media_note = '你必须实际打开并目检每一张目标图片，在 observations 中逐条把「待补」替换为具体可见画面细节（严禁填已检查/OK；打不开图就停止并回报 needs_input）。'
        return (
            f'你是独立评审子 Agent（角色：{role}，阶段：{stage}）。'
            f'仅读取任务包 {packet_path}、锁定技能 {skill_path} 与待审产物。'
            f'严格基于模板 {template_path} 填写全部字段并保存到 {cand_path}（切勿修改 target_sha256、coverage 与 criteria 名称；将 verdict、score 与每条「待补」替换为真实评审结论和具体证据）。'
            f'{media_note}'
            f'写完后必须执行 `{verify_cmd}` 直到返回 "status": "ok" 才可结束。'
            '严禁手写 receipt.json，严禁修改 checkpoint.json，严禁在工作目录留存多余文件。'
        )

    repair = packet.get('repair_feedback') or {}
    repair_note = ''
    if repair.get('source') == 'user':
        repair_note = '按任务包 repair_feedback 中的用户修改意见修订；previous 只供和上一版对照，不替代当前锁定输入。只修改本次指定范围。'

    if packet.get('artifact_type') == 'media_item' and packet.get('fanout', {}).get('target_file'):
        item = packet['fanout']['item']
        size = packet['fanout']['size']
        refs = packet['fanout'].get('reference_images', [])
        ref_text = ''
        if refs:
            lines = '; '.join(f"{r['reference_key']}({r['role']})={r['absolute_path']}" for r in refs)
            ref_text = f'必须将以下已审参考图作为视觉参考传入生图工具以保证人物/道具/场景一致：{lines}。'
        if packet.get('edit_source'):
            repair_note += f"直接编辑原分镜 {packet['edit_source']['absolute_path']}，按 repair_feedback 修改指定区域，保留其他内容。"
        prep_cmd = f'python -m video_flow prepare-media "{run_path}" {task_id} --source "<生成的原图路径>" --prompt "<完整中文生图提示词>"'
        bind_guard = ''
        if packet.get('production', {}).get('production', {}).get('media_mode') == 'hybrid':
            bind_cmd = f'python -m video_flow bind "{run_path}" {task_id} <YOUR_REAL_SUBAGENT_ID>'
            bind_guard = (
                f'调用任何生图工具以前，必须以你实际获得的真实子 Agent ID 执行 `{bind_cmd}`，用实际 ID 替换占位符。'
                '只有绑定成功才能开始生图；ID 不明、已绑定或任务已过期就停止并返回，不要再请求生图。'
            )
        return (
            f'你是独立视觉生成子 Agent（角色：{role}，阶段：{stage}，条目：{item}，目标画幅：{size}）。'
            f'仅读取任务包 {packet_path} 与锁定技能 {skill_path}。一任务只生成一张图，严禁拼图或多镜合并。'
            f'{ref_text}'
            f'{repair_note}'
            f'{bind_guard}'
            f'调用 Codex 原生生图能力出图并自行目检确认构图、角色特征、朝向与起态无硬伤后，直接运行：`{prep_cmd}` 完成画幅归一化、candidate.json 写入与自检，确认输出 "status": "ok" 后返回。'
            '严禁手写 receipt.json 或修改 checkpoint.json。'
        )

    return (
        f'你是独立创作子 Agent（角色：{role}，阶段：{stage}）。'
        f'仅读取任务包 {packet_path} 与锁定技能 {skill_path}（如遇详细字段规范可参考 docs/contracts-v02.md）。'
        f'{repair_note}'
        f'严格复制并填写模板 {template_path} 中的所有占位字段，保存到 {cand_path}。'
        f'写完后必须执行 `{verify_cmd}` 直到返回 "status": "ok" 才可结束。'
        '严禁手写 receipt.json，严禁修改 checkpoint.json，严禁在工作目录留存多余文件。'
    )


def _format_task_card(run_path: Path, packet: dict, *, allow_local_import=False) -> dict:
    task_id = packet['task_id']
    stage = packet['stage']
    item = packet.get('fanout', {}).get('item')
    card = {
        'task_id': task_id,
        'stage': stage,
        'item': item,
        'role': packet['role'],
        'skill': packet['skill'],
        'is_review': bool(packet.get('review_target')),
        'packet_path': str((run_path / 'tasks' / f'{task_id}.json').resolve()),
        'template_path': packet.get('template_path') or str((run_path / 'tasks' / f'{task_id}.template.json').resolve()),
        'skill_path': packet['skill_path'],
        'spawn_args': {
            'fork_turns': 'none',
            'prompt': _build_worker_prompt(run_path, packet),
        },
        'complete_command_after_finish': f'python -m video_flow complete "{run_path}" {task_id} --agent-id <ACTUAL_SUBAGENT_ID>',
    }
    if packet.get('style_pending'):
        card['spawn_args']['prompt'] += ' 未定美术风格，brief.style 只是编剧路由占位，严禁以此锁定视觉方案。'
    if packet.get('concept'):
        card['spawn_args']['prompt'] += ' 按已选 concept 展开，保留已确认的核心概念和结尾。'
    if packet.get('style_lock'):
        card['spawn_args']['prompt'] += ' 严格遵循 style_lock 和用户调整。风格图仅继承视觉特征，不继承身份。'
    if packet.get('review_bundle'):
        card['spawn_args']['prompt'] += ' 汇总 review_bundle，对照盲审复述与需求；存在阻塞时必须 revise，并写明场次、证据与验收条件。'
    if allow_local_import:
        card['optional_import_instead'] = (
            f'python -m video_flow import-media "{run_path}" --stage {stage} --reference-key {item} --file "<LOCAL_IMAGE>"'
        )
        card['media_source_choice'] = '有对应本地图就先执行 optional_import_instead（该项不再 spawn/complete）；否则只走生图。必须在启动该项子 Agent 前二选一。'
    return card


def _collect_brief_directive() -> dict:
    return {
        'directive': 'COLLECT_BRIEF_AND_INIT',
        'stop_for_user': True,
        'active_run': None,
        'forbidden_now': [
            '严禁在聊天框直接编写剧本、分镜、美术设定或视频提示词',
            '严禁替用户编造未确认的时长、风格、目标或硬性约束',
            '严禁直接调用生图工具或在仓库内新建散装文件',
        ],
        'user_message_guide': {
            'goal': '用不超过 5 个简短问题补全并确认 Brief 必填参数，然后立刻调用 init-brief 建单',
            'required_fields_to_confirm': [
                'title（项目名称）及核心创意（如有现成剧本文件路径可一起提供）',
                'goal（brand / conversion / art / entertainment / public / knowledge）与 narrative_form（standalone / serial / documentary / display）',
                '可选风格，留空将在剧本确认后生成五套样片。可用 --style-text 或 --style-reference，风格类别 style（realism / anime / 3d / illustration / ink_wash / stylized / cyberpunk / claymation / documentary）',
                'distribution（horizontal 横屏 / vertical 竖屏）与 duration_seconds（总秒数，如 24 或 30）',
                'constraints（硬性约束/禁区）及是否有自带的参考图片（人物/产品/场景）',
            ],
        },
        'next_command_after_user_confirms': (
            'python -m video_flow init-brief ../video-flow-runs/<project-slug> '
            '--title "<标题>" --goal <goal> --form <narrative_form> [--style <style>] '
            '--distribution <horizontal|vertical> --duration <秒数> '
            '--constraint "<硬性约束1>" --mode codex'
        ),
    }


def init_brief(
    run,
    *,
    title,
    goal,
    form,
    style=None, style_text=None, style_references=None, creative_flow=False, explore_ideas=False,
    distribution,
    duration,
    episodes=1,
    constraints=None,
    facts=None,
    story_file=None,
    mode='codex',
    approval='key_decisions',
    production_config=None,
    preset=None,
    root=None,
):
    """Create brief.json from CLI flags, initialize the run atomically, and set it as active."""
    from . import engine
    base = Path(root).resolve() if root is not None else engine.ROOT
    creative_flow = creative_flow and mode == 'codex'
    require(not explore_ideas or (creative_flow and not story_file), 'concept exploration requires new Codex story')
    if creative_flow:
        from .style_flow import check_image
        for source in style_references or []:
            check_image(Path(source))
    else:
        require(not style_text and not style_references, 'style inputs require Codex creative flow')
    parsed_facts = []
    for raw in (facts or []):
        if '::' in raw:
            claim, source = raw.split('::', 1)
        else:
            claim, source = raw, 'user_supplied'
        parsed_facts.append({'claim': claim.strip(), 'source': source.strip()})
    brief = {
        'title': title,
        'goal': goal,
        'narrative_form': form,
        'distribution': distribution,
        'duration_seconds': duration,
        'episode_count': episodes,
        'production_mode': 'generative',
        'style': style,
        'constraints': list(constraints or ['遵循用户已确认创意，不虚构未授权事实']),
        'facts': parsed_facts,
    }
    if creative_flow:
        brief.update(creative_flow_version=2, explore_ideas=explore_ideas, style=style or 'realism',
                     style_pending=not (style or style_text or style_references))
    brief_check(brief)
    if mode == 'codex':
        media, config = True, production_config or str(base / 'config/production.codex.yaml')
    elif mode == 'production':
        media, config = True, production_config or str(base / 'config/production.example.yaml')
    elif mode == 'text':
        require(not production_config, 'text mode cannot use --production-config')
        media, config = False, None
    else:
        raise FlowError(f'unsupported init-brief mode: {mode}')

    created = engine.initialize(run, brief, approval=approval, root=base, media=media,
                                production_config=config, preset=preset)
    run_path = Path(created['run'])
    if creative_flow:
        from .style_flow import initialize_style
        initialize_style(run_path, style_text=style_text or style, reference_images=style_references)
    story_import = None
    if story_file:
        story_import = engine.import_input(run_path, 'story', story_file)
    set_active_run(run_path, root=base)
    preflight_info = engine.preflight(run_path) if config is not None else None
    return {
        **created,
        'brief': brief,
        'story_import': story_import,
        'preflight': preflight_info,
        'active_run_set': True,
        'next_command': 'python -m video_flow drive',
    }


def drive(run=None, *, new=False, use=None, limit=None, auto_dispatch=True, root=None):
    """Single-entry state-machine driver that tells Codex the exact next action and active guardrails."""
    from . import engine
    base = Path(root).resolve() if root is not None else engine.ROOT

    violations = workspace_hygiene_check(base)
    if violations:
        return {
            'status': 'violations',
            'directive': 'PROTOCOL_VIOLATION',
            'stop_for_user': True,
            'violations': violations,
            'forbidden_now': [
                '严禁继续执行任何创作或派单动作',
                '严禁在仓库根目录直接写入剧本、分镜、提示词或图片文件',
            ],
            'required_actions': [
                '请立即清理或移出上述仓库根目录的散装创作文件',
                '清理完成后重新运行 `python -m video_flow drive` 回归正式状态机',
            ],
        }

    if use:
        run_path = Path(set_active_run(use, root=base))
    elif new:
        return _collect_brief_directive()
    elif run:
        run_path = Path(run).resolve()
        if (run_path / 'checkpoint.json').is_file():
            set_active_run(run_path, root=base)
    else:
        run_path = get_active_run(root=base)
        if run_path is None:
            return _collect_brief_directive()

    require((run_path / 'checkpoint.json').is_file(), f'run not initialized: {run_path}')
    state = read(run_path / 'checkpoint.json')
    engine.integrity(run_path, state)
    auto_actions = []

    media_mode = None
    workflow_preset = 'strict'
    if state.get('version') == '0.2.0':
        pre = engine.preflight(run_path)
        if pre['status'] != 'ready':
            return {
                'directive': 'FIX_PREFLIGHT',
                'stop_for_user': True,
                'active_run': str(run_path),
                'preflight': pre,
                'forbidden_now': ['严禁强行派发未就绪的媒体通道', '严禁私自调用未授权付费工具'],
                'user_message_guide': {'ask_user': '请先修复 preflight 阻塞项或切换合规配置后再继续。'},
            }
        media_mode = pre['media_mode']
        workflow_preset = pre.get('workflow_preset', 'strict')

    guide = engine.next_tasks(run_path, limit=limit)

    # Auto-run deterministic production_plan in standard preset to eliminate pointless subagent churn.
    if (auto_dispatch and state.get('version') == '0.2.0' and workflow_preset == 'standard'
            and any(d['stage'] == 'production_plan' for d in guide.get('dispatchable', []))):
        ap = engine.auto_plan(run_path)
        auto_actions.append(
            f"auto-plan completed ({ap['auto_plan']['segments']} segments, {ap['auto_plan']['boards']} boards)"
        )
        guide = engine.next_tasks(run_path, limit=limit)

    action = guide['action']
    creative = engine.creative_enabled(run_path, state)
    if creative and action == 'dispatch' and auto_dispatch:
        stages = {d['stage'] for d in guide['dispatchable']}
        if 'story' in stages and engine.artifact(run_path, state, 'brief').get('explore_ideas') and 'concept' not in state['artifacts']:
            from .concepts import directive
            return directive(run_path, limit)
        if 'story_review' in stages:
            from .creative import review_directive
            directive = review_directive(run_path, state, limit)
            if directive:
                return directive
        if 'style' in stages and 'style_lock' not in state['artifacts']:
            from .style_flow import style_directive
            result = style_directive(run_path, state)
            result['active_run'] = str(run_path)
            if 'preview_tasks' in result:
                result['preview_tasks'] = result['preview_tasks'][:guide['max_concurrent_media']]
            return result

    if action == 'ready_to_package':
        val = engine.validate(run_path, scope='delivery')
        if creative:
            from .creative_report import render
            val['project_index'] = render(run_path, engine.preview(run_path)['preview_html'])
        return {
            'directive': 'READY_TO_PACKAGE',
            'stop_for_user': False,
            'active_run': str(run_path),
            'auto_actions_performed': auto_actions,
            'validation': val,
            'forbidden_now': [
                '严禁宣称外部视频已生成或已验证',
                '导出任何目标的制作包后必须运行 verify-package；本地通过不等于平台已验',
            ],
            'package_commands': {
                'seedance25': f'python -m video_flow package "{run_path}" --format external-production --target seedance25 --out "{run_path.parent / (run_path.name + "-seedance25")}"',
                'universal': f'python -m video_flow package "{run_path}" --format external-production --target universal --out "{run_path.parent / (run_path.name + "-universal")}"',
                'kling': f'python -m video_flow package "{run_path}" --format external-production --target kling --out "{run_path.parent / (run_path.name + "-kling")}"',
            },
            'user_message_guide': {'must_show': ['机械校验结果', '实图目检状态', '外部视频生成待用户上传执行的诚实声明']},
        }

    if action == 'awaiting_approval':
        prev = engine.preview(run_path)
        auto_actions.append(f"generated visual review board: {prev['preview_html']}")
        if creative:
            from .creative_report import render
            prev['project_index'] = render(run_path, prev['preview_html'])
        gates = []
        for g in guide['awaiting_approval']:
            if creative and g['reviews'] == 'board_media':
                g = dict(g, edit_one=f'python -m video_flow invalidate "{run_path}" board_media --item <SB编号> --reason "<画面修改意见>"')
            gates.append({
                **g,
                'preview_html': prev['preview_html'],
                'revise_command_if_user_rejects': (
                    f'python -m video_flow invalidate "{run_path}" {g["reviews"]} --reason "<用户具体修改意见>"'
                ),
            })
        return {
            'directive': 'STOP_FOR_USER_APPROVAL',
            'stop_for_user': True,
            'active_run': str(run_path),
            'auto_actions_performed': auto_actions,
            'preview_html': prev['preview_html'],
            'awaiting_approval': gates,
            **({'project_index':prev['project_index']} if creative else {}),
            'forbidden_now': [
                '必须立即停止所有工具调用并回复用户，等待用户明确决定',
                '严禁自动调用 approve 或替用户编造批准理由',
                '严禁跳过确认直接进入下一阶段',
            ],
            'user_message_guide': {
                'must_show': [
                    '待批准阶段名称与核心作品要点摘要',
                    '独立评审的评分、结论与残留 P2 建议',
                    f'可视化审片看板路径：{prev["preview_html"]}',
                ],
                'ask_user': '请确认通过，或直接指出要修改的具体场次/镜头/图片。',
            },
        }

    if action == 'wait_in_flight':
        from .imports import can_offer_import_choice
        state = read(run_path / 'checkpoint.json')
        cards = []
        for item in guide['in_flight']:
            t = state['tasks'][item['task_id']]
            pkt = read(run_path / t['path'])
            card = _format_task_card(run_path, pkt, allow_local_import=can_offer_import_choice(run_path, t, pkt))
            cards.append(dict(card, status=t['status'], agent_id=t.get('agent_id')))
        if creative:
            from .creative import combine_cards
            cards = combine_cards(run_path, cards)
        return {
            'directive': 'WAIT_OR_COMPLETE_IN_FLIGHT',
            'stop_for_user': False,
            'active_run': str(run_path),
            'auto_actions_performed': auto_actions,
            'in_flight_tasks': cards,
            'forbidden_now': [
                '严禁重复派发已在途的同一阶段/条目',
                '若子 Agent 尚未启动，按媒体卡片先选导入或按 spawn_args 启动；已启动不得另选导入，完成后执行 complete_command_after_finish',
                '严禁主 Agent 自己顶替子 Agent 编写 candidate.json',
            ],
            'next_step_after_complete': '本批任务全部导入或 complete 后，立即再次执行 `python -m video_flow drive`',
        }

    if action == 'blocked':
        return {
            'directive': 'STOP_BLOCKED',
            'stop_for_user': True,
            'active_run': str(run_path),
            'auto_actions_performed': auto_actions,
            'blocked': guide['blocked'],
            'forbidden_now': [
                '严禁绕过阻塞项或伪造缺失输入',
                '必须向用户如实报告具体阻塞对象与解决方式',
            ],
            'user_message_guide': {'ask_user': '请根据 blocked 列表补齐外部输入/工具条件，或决定是否局部返修/重开。'},
        }

    if action == 'dispatch':
        if not auto_dispatch:
            return {
                'directive': 'DISPATCH_READY_PREVIEW',
                'stop_for_user': False,
                'active_run': str(run_path),
                'auto_actions_performed': auto_actions,
                'dispatchable': guide['dispatchable'],
                'forbidden_now': ['严禁主 Agent 自己创作产物；必须通过 dispatch + 全新上下文子 Agent 执行'],
            }

        spawn_cards = []
        import_only = []
        for entry in guide['dispatchable']:
            if entry.get('executor') == 'import_only':
                import_only.append(entry)
                continue
            allow_local_import = media_mode == 'hybrid' and entry.get('executor') == 'codex_image_or_import'
            if allow_local_import:
                from .imports import reserve_media_choice
                packet = reserve_media_choice(run_path, entry['stage'], entry['item'])
            else:
                packet = engine.dispatch(run_path, entry['stage'], entry.get('item'))
            label = f"{entry['stage']}/{entry['item']}" if entry.get('item') else entry['stage']
            auto_actions.append(f"dispatched {label} -> {packet['task_id']}")
            spawn_cards.append(_format_task_card(run_path, packet, allow_local_import=allow_local_import))

        if creative:
            from .creative import combine_cards
            spawn_cards = combine_cards(run_path, spawn_cards)
        if not spawn_cards and import_only:
            return {
                'directive': 'STOP_FOR_LOCAL_MEDIA_IMPORT',
                'stop_for_user': True,
                'active_run': str(run_path),
                'auto_actions_performed': auto_actions,
                'import_required': [
                    {'stage': x['stage'], 'item': x['item'], 'command': x['import_command_hint']}
                    for x in import_only
                ],
                'forbidden_now': [
                    '当前模式为纯本地导入（import），严禁擅自调用生图工具',
                    '必须等待用户提供本地 PNG 路径并通过 import-media 登记',
                ],
                'user_message_guide': {'ask_user': '请提供上述资产/首帧对应的本地图片路径以导入，或改用 --mode codex 开启 Codex 生图。'},
            }

        has_review = any(c['is_review'] for c in spawn_cards)
        has_media = any(c['stage'] in ('asset_media', 'board_media') for c in spawn_cards)
        forbidden = [
            '严禁主 Agent 在聊天框编写创作产物或直接替子 Agent 写 candidate.json',
            '必须使用 fork_turns="none" 启动全新上下文子 Agent，完整传入 spawn_args.prompt',
        ]
        if has_review:
            forbidden.append('评审子 Agent 必须使用与本 run 全部作者不同的全新 agent_id')
        if has_media:
            forbidden.append('仅 native_quad 任务允许四格合图，其他任务严格单图；主 Agent 禁止直接生图')
        if any('optional_import_instead' in c for c in spawn_cards):
            forbidden.append('媒体卡片必须在启动前选择导入或生图，不能双走；导入成功后该项无需 spawn 或 complete')

        return {
            'directive': 'SPAWN_SUBAGENTS',
            'stop_for_user': False,
            'active_run': str(run_path),
            'auto_actions_performed': auto_actions,
            'tasks': spawn_cards,
            'forbidden_now': forbidden,
            'next_step_after_complete': '本批各项导入或执行完 complete_command_after_finish 后，立即再次执行 `python -m video_flow drive`',
        }

    return {
        'directive': 'IDLE',
        'stop_for_user': True,
        'active_run': str(run_path),
        'auto_actions_performed': auto_actions,
        'status': engine.status(run_path),
    }
