"""Project-local navigation and evidence for creative runs. No external requests."""
from html import escape
from pathlib import Path
from urllib.parse import quote
from .storage import read, inside


def render(run, preview):
    from .engine import artifact
    run = Path(run).resolve()
    state = read(run / 'checkpoint.json')
    brief = artifact(run, state, 'brief')
    nav = []
    sections = []
    def link(label, file):
        path = Path(file).resolve()
        if path.is_relative_to(run) and path.is_file():
            nav.append(f'<a href="{quote(path.relative_to(run).as_posix())}">{escape(label)}</a>')

    link('审片看板', preview)
    if 'style_lock' in state['artifacts']:
        link('已定风格', run / 'style/style_board.html')
        link('风格对比', run / 'style/style_selection.html')
    for key, label in [('story','剧本'),('storyboard','文字分镜'),('edit_sound','剪辑与声音'),('video_prompts','视频提示词')]:
        if key in state['artifacts']:
            link(label, inside(run, state['artifacts'][key]['path'], True))
    stage = state['stages']['story_review']
    if stage.get('task_id'):
        task = read(inside(run, state['tasks'][stage['task_id']]['path'], True))
        bundle = task.get('review_bundle')
        if bundle:
            names = dict(audience='观众盲审', strategy='广告策略', script_doctor='编剧', director='导演')
            for key, report in bundle['role_reviews'].items():
                rows = ''.join(f'<tr><td>{escape(row["name"])}</td><td>{row["score"]} / 4</td>'
                               f'<td>{escape(row["evidence"])}</td></tr>' for row in report['criteria'])
                issues = ''.join('<p>' + ' · '.join(escape(row[k]) for k in
                                 ('severity','location','observation','evidence','repair_goal','acceptance')) + '</p>'
                                 for row in report['findings'])
                observations = ''.join(f'<p>{escape(k)} · {escape(str(v))}</p>'
                                       for k,v in report.get('audience_observations', {}).items())
                sections.append(f'<article><h2>{names[key]} · {escape(report["verdict"])}</h2>'
                                f'{observations}<table>{rows}</table>{issues}</article>')
    for key in ('asset_media','board_media'):
        results = state['stages'].get(key, {}).get('results', {})
        if not results:
            continue
        images = []
        for name, row in sorted(results.items()):
            path = inside(run, row['file'], True)
            src = quote(path.relative_to(run).as_posix())
            images.append(f'<figure><a href="{src}"><img loading="lazy" src="{src}"></a>'
                          f'<figcaption>{escape(name)} · v{row.get("revision",1)}</figcaption></figure>')
        sections.append('<h2>' + ('分镜' if key == 'board_media' else '资产') +
                        '</h2><section>' + ''.join(images) + '</section>')
    output = run / 'index.html'
    output.write_text("""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Video Flow 制作档案</title><style>
body{margin:auto;max-width:1080px;padding:4vw;background:#f4f6fa;color:#183347;font:16px/1.6 system-ui}
a{color:#006c60;display:inline-block;margin:4px 16px 4px 0}article{background:white;padding:20px;margin:16px 0}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
figure{margin:0}img{max-width:100%}table{width:100%;border-collapse:collapse}
td{padding:8px;border-top:1px solid #d6e0ea}td:nth-child(2){white-space:nowrap}
</style><small>VIDEO FLOW / 制作档案</small>""" +
                      '<h1>' + escape(brief['title']) + '</h1>' + ''.join(nav + sections), encoding='utf8')
    return str(output)
