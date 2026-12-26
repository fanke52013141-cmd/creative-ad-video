"""CLI for the local Video Flow execution protocol."""
import argparse
import json
import sys
from pathlib import Path
from . import engine
from .contracts import FlowError
from .storage import read, tree_digest


def _init_options(args):
    mode = args['mode']
    config = args['production_config']
    media = args['media']
    if mode == 'codex':
        return True, config or str(engine.ROOT / 'config/production.codex.yaml')
    if mode == 'production':
        return True, config or str(engine.ROOT / 'config/production.example.yaml')
    if mode == 'legacy-media':
        if config:
            raise FlowError('legacy-media mode cannot use --production-config; choose --mode production or --mode codex')
        return True, None
    if mode == 'text' and (media or config):
        raise FlowError('text mode cannot use --media or --production-config')
    return media, config


def _entry_summary(run, state=None, *, legacy_media=False):
    run = Path(run)
    state = state if state is not None else read(run / 'checkpoint.json')
    workflow = read(run / 'standard' / 'workflow.json')
    production_path = run / 'standard' / 'production.json'
    if 'production.json' in state.get('standard_hashes', {}):
        bundle = read(production_path)
        production = bundle['production']
        provider_exec = bundle['provider'].get('execution_mode')
        is_codex = production['media_mode'] in ('generate', 'hybrid') and provider_exec == 'codex_native'
        summary = {'mode': 'codex' if is_codex else 'production',
                   'prompt_style': production.get('prompt_style', 'legacy'),
                   'media_mode': production['media_mode'],
                   'review_protocol': workflow.get('review_protocol', 'legacy'),
                   'frame_contract': production.get('frame_contract', 'legacy'),
                   'paid_generation_declared': production['budget']['paid_generation_authorized'],
                   'automatically_invokes_generation': False}
        if is_codex:
            summary['image_fit'] = production.get('image_fit', 'exact')
            summary['workflow_preset'] = production.get('workflow_preset', 'strict')
        return summary
    if state.get('delivery_level') == 'preproduction_text_and_reference_media':
        legacy_media = True
    return {'mode': 'legacy-media' if legacy_media else 'text', 'media_mode': None,
            'paid_generation_declared': False, 'automatically_invokes_generation': False}


def main():
    parser = argparse.ArgumentParser(prog='python -m video_flow')
    sub = parser.add_subparsers(dest='command', required=True)
    drv = sub.add_parser('drive', help='single-entry state-machine driver for Codex')
    drv.add_argument('run', nargs='?', default=None, help='optional run directory (defaults to active run)')
    drv.add_argument('--new', action='store_true', help='explicitly start a new video project')
    drv.add_argument('--use', default=None, help='switch active run pointer to an existing run directory')
    drv.add_argument('--limit', type=int, default=None, help='override max concurrent dispatch batch size')
    drv.add_argument('--no-auto-dispatch', action='store_true', help='inspect ready tasks without auto-dispatching')

    ib = sub.add_parser('init-brief', help='create brief.json from flags, initialize run, and set active pointer')
    ib.add_argument('run')
    ib.add_argument('--title', required=True)
    ib.add_argument('--goal', required=True, choices=['brand', 'conversion', 'art', 'entertainment', 'public', 'knowledge'])
    ib.add_argument('--form', required=True, choices=['standalone', 'serial', 'documentary', 'display'])
    ib.add_argument('--explore-ideas', action='store_true', help='request three independent creative directions')
    concept = sub.add_parser('concept-select')
    concept.add_argument('run', type=Path)
    concept.add_argument('selection', choices=('story','visual','subject'))
    ib.add_argument('--style', default=None,
                    help='visual family for route selection; defaults to realism in creative-flow mode')
    ib.add_argument('--style-text', default=None,
                    help='user-approved free-form visual style to extract and lock')
    ib.add_argument('--style-reference', action='append', default=None,
                    help='style reference image path (repeatable, style only unless explicitly bound later)')
    ib.add_argument('--legacy-flow', action='store_true',
                    help='disable the v2 style intake/preview/lock flow for this run')
    ib.add_argument('--distribution', required=True, choices=['horizontal', 'vertical'])
    ib.add_argument('--duration', required=True, type=float)
    ib.add_argument('--episodes', type=int, default=1)
    ib.add_argument('--constraint', action='append', dest='constraints', default=None, help='hard constraint (repeatable)')
    ib.add_argument('--fact', action='append', dest='facts', default=None, help='verified fact as "claim::source" (repeatable)')
    ib.add_argument('--story-file', default=None, help='optional raw story UTF-8 text file to import immediately')
    ib.add_argument('--mode', choices=['codex', 'production', 'text'], default='codex')
    ib.add_argument('--approval', choices=['key_decisions', 'automatic'], default='key_decisions')
    ib.add_argument('--production-config', default=None)
    ib.add_argument('--preset', choices=['strict', 'standard'], default=None)

    style_intake = sub.add_parser('style-intake', help='replace v2 style intake before analysis')
    style_intake.add_argument('run')
    style_intake.add_argument('--style-text', default=None)
    style_intake.add_argument('--reference', action='append', default=None)
    style_analysis = sub.add_parser('style-submit-analysis', help='submit art-director style analysis JSON')
    style_analysis.add_argument('run')
    style_analysis.add_argument('--file', required=True)
    style_proposals = sub.add_parser('style-submit-proposals', help='submit five style proposals JSON')
    style_proposals.add_argument('run')
    style_proposals.add_argument('--file', required=True)
    style_preview = sub.add_parser('style-record-preview', help='register a real generated style preview')
    style_preview.add_argument('run')
    style_preview.add_argument('option_id')
    style_preview.add_argument('--file', required=True)
    style_lock = sub.add_parser('style-lock', help='lock a user-selected generated style option')
    style_lock.add_argument('run')
    style_lock.add_argument('selection')
    style_lock.add_argument('--adjustments', default=None)

    init = sub.add_parser('init')
    init.add_argument('run')
    init.add_argument('--brief', required=True)
    init.add_argument('--approval', choices=['key_decisions', 'automatic'], default='key_decisions')
    init.add_argument('--mode', choices=['text', 'production', 'codex', 'legacy-media'],
                      help='select text, Codex hybrid production, import-only production, or compatibility mode')
    init.add_argument('--media', action='store_true', help='include reference-media fanout stages')
    init.add_argument('--production-config', default=None, help='opt in to v0.2 external production workflow')
    init.add_argument('--preset', choices=['strict', 'standard'], default=None,
                      help='workflow strictness preset (standard streamlines routine gates; strict enforces all gates)')
    for name in ('status', 'audit', 'preflight'):
        sub.add_parser(name).add_argument('run')
    nxt = sub.add_parser('next')
    nxt.add_argument('run')
    nxt.add_argument('--limit', type=int, default=None, help='override max concurrent batch size')
    verify_cand = sub.add_parser('verify-candidate')
    verify_cand.add_argument('run')
    verify_cand.add_argument('task_id')
    comp = sub.add_parser('complete')
    comp.add_argument('run')
    comp.add_argument('task_id')
    comp.add_argument('--agent-id', required=True, help='real Codex subagent ID')
    prep = sub.add_parser('prepare-media')
    prep.add_argument('run')
    prep.add_argument('task_id')
    prep.add_argument('--source', required=True, help='path to Codex-generated image')
    prep.add_argument('--prompt', required=True, help='exact image prompt sent to generator')
    prep.add_argument('--model', default='codex-image')
    prep.add_argument('--quality', default='standard')
    norm = sub.add_parser('normalize-image')
    norm.add_argument('source')
    norm.add_argument('--out', required=True)
    norm.add_argument('--size', required=True, help='target WIDTHxHEIGHT, e.g. 1280x720')
    norm.add_argument('--fit', choices=['exact', 'cover', 'contain'], default='cover')
    prev = sub.add_parser('preview')
    prev.add_argument('run')
    prev.add_argument('--out', default=None, help='optional output HTML path (defaults to RUN/preview/review_board.html)')
    package = sub.add_parser('package')
    package.add_argument('run')
    package.add_argument('--format', choices=['audit', 'external-production'], default=None)
    package.add_argument('--target', choices=['seedance25', 'universal', 'kling'], default='seedance25',
                         help='delivery package target format (seedance25, universal, or kling)')
    package.add_argument('--out', default=None)
    check = sub.add_parser('validate')
    check.add_argument('run')
    check.add_argument('--scope', choices=['delivery'], default='delivery')
    sub.add_parser('verify-package').add_argument('path')
    imported = sub.add_parser('import-media')
    imported.add_argument('run')
    imported.add_argument('--reference-key', required=True)
    imported.add_argument('--file', required=True)
    imported.add_argument('--stage', choices=['asset_media', 'board_media'], default='asset_media')
    raw = sub.add_parser('import-input')
    raw.add_argument('run')
    raw.add_argument('--kind', choices=['story'], required=True)
    raw.add_argument('--file', required=True)
    ap = sub.add_parser('auto-plan')
    ap.add_argument('run')
    ap.add_argument('--no-auto-review', action='store_true', help='generate plan only; leave production_plan_review to a Codex reviewer')
    inh = sub.add_parser('inherit-assets')
    inh.add_argument('run')
    inh.add_argument('--from-run', required=True, help='previous episode/run directory to inherit accepted asset_media from')
    inh.add_argument('--keys', default=None, help='comma-separated reference_keys to inherit (default: all matching pending keys)')
    impact = sub.add_parser('impact')
    impact.add_argument('run')
    impact.add_argument('--reference-key', required=True)
    sub.add_parser('protocol')
    dispatch = sub.add_parser('dispatch')
    dispatch.add_argument('run')
    dispatch.add_argument('stage')
    dispatch.add_argument('item', nargs='?', help='fanout item id (media stages)')
    bind = sub.add_parser('bind')
    bind.add_argument('run')
    bind.add_argument('task_id')
    bind.add_argument('agent_id')
    submit = sub.add_parser('submit')
    submit.add_argument('run')
    submit.add_argument('task_id')
    retry = sub.add_parser('retry')
    retry.add_argument('run')
    retry.add_argument('task_id')
    retry.add_argument('--reason', required=True)
    retry.add_argument('--kind', choices=['rework', 'needs_input', 'tool_blocked'], default='rework')
    resume = sub.add_parser('resume')
    resume.add_argument('run')
    resume.add_argument('task_id')
    resume.add_argument('--reason', required=True)
    approval = sub.add_parser('approve')
    approval.add_argument('run')
    approval.add_argument('stage')
    approval.add_argument('--actor', required=True)
    approval.add_argument('--reason', required=True)
    invalid = sub.add_parser('invalidate')
    invalid.add_argument('run')
    invalid.add_argument('stage')
    invalid.add_argument('--reason', required=True)
    invalid.add_argument('--item', default=None, help='reopen a single fanout item instead of the whole stage')
    sub.add_parser('doctor')
    args = vars(parser.parse_args())
    command = args.pop('command')
    try:
        if command == 'doctor':
            workflow = engine.load_yaml(engine.ROOT / 'config/workflow.yaml')
            from .production_runtime import materialize_workflow
            legacy = materialize_workflow(workflow)
            production = materialize_workflow(workflow, True)
            engine.graph_check(legacy)
            engine.graph_check(production)
            engine.graph_check(materialize_workflow(workflow, True, dynamic=True))
            routes = engine.load_yaml(engine.ROOT / 'config/routes.yaml')
            names = {x['skill'] for x in production['stages']} - {'$writer'} | {r['writer'] for r in routes['rules'] if r.get('supported') and r.get('writer')}
            for row in legacy['stages'] + production['stages']:
                names.update(row.get('fanout', {}).get('skill_by_kind', {}).values())
            missing = [x for x in sorted(names) if not (engine.skill_dir(engine.ROOT, x) / 'SKILL.md').is_file()]
            if missing:
                raise FlowError('missing skills: ' + ', '.join(missing))
            result = {'status': 'ok', 'stages': len(legacy['stages']), 'production_stages': len(production['stages']), 'skills': {x: tree_digest(engine.skill_dir(engine.ROOT, x)) for x in sorted(names)},
                      'subagent_execution': 'Codex coordinator tools (spawn_agent + complete); not spawned directly by CLI', 'enforcement': 'acceptance'}
        elif command == 'drive':
            from .driver import drive as run_drive
            result = run_drive(args['run'], new=args['new'], use=args['use'],
                               limit=args['limit'], auto_dispatch=not args['no_auto_dispatch'])
        elif command == 'init-brief':
            from .driver import init_brief as run_init_brief
            result = run_init_brief(
                args['run'], title=args['title'], goal=args['goal'], form=args['form'],
                style=args['style'], style_text=args['style_text'], style_references=args['style_reference'],
                creative_flow=not args['legacy_flow'], explore_ideas=args['explore_ideas'], distribution=args['distribution'], duration=args['duration'],
                episodes=args['episodes'], constraints=args['constraints'], facts=args['facts'],
                story_file=args['story_file'], mode=args['mode'], approval=args['approval'],
                production_config=args['production_config'], preset=args['preset'],
            )
            result['entry'] = _entry_summary(args['run'])
        elif command == 'concept-select':
            from .concepts import select
            result = select(args['run'].resolve(), args['selection'])
        elif command == 'style-intake':
            from .style_flow import initialize_style
            result = initialize_style(args['run'], style_text=args['style_text'], reference_images=args['reference'])
        elif command == 'style-submit-analysis':
            from .style_flow import submit_analysis
            result = submit_analysis(args['run'], read(Path(args['file'])))
        elif command == 'style-submit-proposals':
            from .style_flow import submit_proposals
            result = submit_proposals(args['run'], read(Path(args['file'])))
        elif command == 'style-record-preview':
            from .style_flow import record_preview
            result = record_preview(args['run'], args['option_id'], args['file'])
        elif command == 'style-lock':
            from .style_flow import lock_style
            result = lock_style(args['run'], args['selection'], adjustments=args['adjustments'])
        elif command == 'init':
            media, config = _init_options(args)
            result = engine.initialize(args['run'], read(Path(args['brief'])), args['approval'],
                                       media=media, production_config=config, preset=args['preset'])
            result['entry'] = _entry_summary(args['run'], legacy_media=media and config is None)
        elif command == 'next':
            result = engine.next_tasks(**args)
        elif command == 'auto-plan':
            result = engine.auto_plan(args['run'], auto_review=False if args['no_auto_review'] else None)
            result['entry'] = _entry_summary(args['run'])
        elif command == 'inherit-assets':
            keys = [k.strip() for k in args['keys'].split(',') if k.strip()] if args['keys'] else None
            result = engine.inherit_assets(args['run'], args['from_run'], keys=keys)
            result['entry'] = _entry_summary(args['run'])
        elif command == 'normalize-image':
            from .media import normalize_image
            result = normalize_image(args['source'], args['out'], args['size'], fit=args['fit'])
        else:
            result = getattr(engine, command.replace('-', '_'))(**args)
            if command in ('status', 'complete', 'submit'):
                result['entry'] = _entry_summary(args['run'])
        if result.get('status') in ('blocked', 'violations') or result.get('passed') is False:
            print(json.dumps(result, ensure_ascii=False, indent=2), file=sys.stderr)
            raise SystemExit(1)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (FlowError, OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'blocked', 'reason': str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
