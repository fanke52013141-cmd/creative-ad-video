"""Cross the user-facing CLI from local image import to a verified package.

Creative outputs and imagery are deterministic synthetic fixtures. This verifies
the protocol, handoffs, approvals and package, not generated media quality.
"""
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from tests.test_cli_entry_modes import cli, BRIEF
from tests.test_dynamic_workflow import dynamic_candidate
from tests import test_v02_pipeline as fixtures
from video_flow import engine
from video_flow.production_runtime import plan_from_inputs, queue
from video_flow.storage import digest, read


def exercise_import_workflow(base):
    run = base/'local-import-run'
    created = cli('init', run, '--brief', BRIEF, '--mode', 'production')
    assert created['entry']['media_mode'] == 'import'
    assert cli('preflight', run)['status'] == 'ready'
    assert cli('validate', run, ok=False)['status'] == 'blocked'

    scene = fixtures.V02PipelineTests()
    scene.run = run
    scene.fixtures = fixtures.f01_artifacts()
    scene.fixtures['style']['items'].append({'id':'SECOND_LIGHT','axis':'lighting',
        'rule':'Only the seventh shot introduces amber bounce','story_reason':'A shot-local reveal'})
    scene.fixtures['storyboard']['frame_rule_scope'] = {
        'brief':{'0':'all','1':[]},
        'style':{'LIGHT':'all','SECOND_LIGHT':['S007']},
    }
    for shot in scene.fixtures['storyboard']['items']:
        shot.update(shot_size='中景', camera_position='平视')
        for binding in shot['asset_bindings']:
            binding['visible_in_first_frame'] = not binding['asset_id'].startswith('PROP')
    for asset in scene.fixtures['assets']['items']:
        if asset['kind'] == 'prop':
            asset['display_name'] = '铅笔'

    media_count = {'asset_media': 0, 'board_media': 0}
    approvals = []
    videos = []
    preview_dir = base/'synthetic-media'
    preview_dir.mkdir()
    for _ in range(100):
        snapshot = cli('status', run)
        if all(x['status'] == 'accepted' for x in snapshot['stages'].values()):
            break
        approval = next((k for k,v in snapshot['stages'].items() if v['status'] == 'awaiting_approval'), None)
        if approval:
            cli('approve', run, approval, '--actor', 'fixture-human-approval',
                '--reason', 'Offline test of the manual approval gate; no live creative approval')
            approvals.append(approval)
            continue
        assert snapshot['ready'], snapshot
        stage = snapshot['ready'][0]
        item = None
        if stage in snapshot['ready_items']:
            item = snapshot['ready_items'][stage][0]
        if stage in media_count:
            state = read(run/'checkpoint.json')
            row = next(x for x in engine.standard(run,state)['stages'] if x['id']==stage)
            args = {a: engine.artifact(run,state,a) for a in row['inputs']}
            profile = read(run/'standard/production.json')
            want = next(x for x in queue(row,args,profile) if x['item']==item)
            width, height = map(int,want['size'].split('x'))
            image_file = preview_dir/f'{stage}-{media_count[stage]}.png'
            Image.new('RGB',(width,height),(45,70+media_count[stage],110)).save(image_file)
            imported = cli('import-media',run,'--stage',stage,'--reference-key',item,'--file',image_file)
            assert imported['import_operation']['source_sha256']==digest(image_file)
            media_count[stage]+=1
            continue
        packet = cli('dispatch',run,stage,*([item] if item else []))
        cli('bind',run,packet['task_id'],('fixture-reviewer-' if packet['review_target'] else 'fixture-writer-')+packet['task_id'])
        if packet['review_target']:
            candidate = scene.review_candidate(packet)
        elif stage == 'production_plan':
            candidate = plan_from_inputs(packet['inputs'],packet['production'])
        elif stage == 'video_prompts':
            candidate = dynamic_candidate(packet)
            videos.append(candidate['video_id'])
        else:
            candidate = scene.fixtures[stage]
        scene.put(packet, candidate)
        cli('submit',run,packet['task_id'])
    else:
        raise AssertionError('production did not complete within 100 steps')

    assert len(snapshot['stages'])==18
    assert media_count=={'asset_media':6,'board_media':12},media_count
    assert len(videos)==2 and len(approvals)>=3,(videos,approvals)
    accepted = cli('validate',run)
    assert accepted['status']=='ready_for_export' and accepted['audit']['status']=='clean'
    package = base/'verified-package'
    cli('package',run,'--format','external-production','--out',package)
    verification = cli('verify-package',package)
    assert verification['passed']
    files = verification['files_checked']
    assert verification['images_decoded'] > 0
    return dict(mode=created['entry'], stages=len(snapshot['stages']), approvals=approvals,
                imported=media_count, videos=videos, files=files, package=verification,
                evidence='CLI, synthetic local PNGs; no model generation or audiovisual quality claim')


class FullCLIImportAcceptance(unittest.TestCase):
    def test_offline_production_import_from_init_to_verified_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt=exercise_import_workflow(Path(tmp))
            self.assertEqual(18,receipt['stages'])
