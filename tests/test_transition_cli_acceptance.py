"""Independent CLI acceptance of planned joins using supplied synthetic images only."""
from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch

from tests import test_cli_import_acceptance as harness
from tests.test_cli_entry_modes import cli


BASE_ARTIFACTS = harness.fixtures.f01_artifacts
BASE_WORKER = harness.dynamic_candidate
IN_SHOT = '衣袖自然遮挡半个画面后掠过，仍见原来的水岸。'
IN_JOIN = '水滴擦过杯口时'
POST_JOIN = '旗布恰好铺满镜面时'
INCOMING_SOUND = '先听见新岸线的脚步声'
CLEAN_STATE = '干净首帧的现代水岸；保留人物与空间。'


def transition_artifacts():
    values = BASE_ARTIFACTS()
    story, board = values['story'], values['storyboard']
    story['transition_intents'] = [dict(id='BR01', from_scene_id='SC001',
        to_scene_id='SC002', purpose='让观众在一阵风里认出年代转换。',
        bridge='借旗布遮满镜面的瞬间更换时代。', reveal='先听新脚步，揭开后再见新岸线。')]
    edges = []
    for index in range(1,12):
        edge = dict(id=f'E{index:03d}', from_shot_id=f'S{index:03d}',
                    to_shot_id=f'S{index+1:03d}', method='straight_cut',
                    exit_cue=f'上一动作第{index}拍落定', entry_cue=f'下一动作第{index+1}拍开始',
                    cut_cue=f'第{index}下轻响刚落时')
        if index == 1:
            edge.update(method='action_match', exit_cue='水滴向右落下', entry_cue='下一机位水滴继续向右',
                        cut_cue=IN_JOIN)
        if index == 6:
            edge.update(intent_id='BR01', method='occlusion_cut', exit_cue='前景旗布由左扫到右',
                        entry_cue='旗布同向揭开，显出新岸线', cut_cue=POST_JOIN,
                        audio_bridge='j_cut', audio_cue=INCOMING_SOUND)
        edges.append(edge)
    board['transition_edges'] = edges
    board['items'][6]['start_state'] = CLEAN_STATE
    return values


def canonical_worker(packet):
    candidate = BASE_WORKER(packet)
    for row in candidate['timeline']:
        row.pop('transition', None)
    if candidate['video_id'] == 'V002':
        candidate['timeline'][1]['action'] = IN_SHOT
    return candidate


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exercise_transition_acceptance(base):
    # Only the fixture writers' creative candidates are substituted.
    # All CLI subprocesses, materials, planning, approvals, packaging and
    # independent verification are real. No paid generation is possible here.
    with patch.object(harness.fixtures, 'f01_artifacts', transition_artifacts), \
            patch.object(harness, 'dynamic_candidate', canonical_worker):
        receipt = harness.exercise_import_workflow(base)
    out = base/'verified-package'
    manifest_path = out/'_校验'/'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    assert manifest['transition_protocol'] == 'edge_v1'
    assert len(manifest['transition_routes']) == 11
    assert len(manifest['boards']) == len(manifest['shots']) == 12
    prompts = [(out/seg['prompt_path']).read_text(encoding='utf-8-sig') for seg in manifest['segments']]
    assert len(prompts) == 2 and prompts[0].count(IN_JOIN) == 1 and IN_JOIN not in prompts[1]
    assert sum(p.count(IN_SHOT) for p in prompts) == 1
    assert all(POST_JOIN not in p for p in prompts)
    assert prompts[0].count('前景旗布由左扫到右') == 1
    assert '旗布同向揭开，显出新岸线' not in prompts[0]
    assert prompts[1].count('旗布同向揭开，显出新岸线') == 1
    assert '前景旗布由左扫到右' not in prompts[1]
    assert all(INCOMING_SOUND not in p for p in prompts)

    handoff = out/manifest['transition_handoff_path']
    assert handoff.parent == out and handoff.name == '剪辑交接.txt'
    printable = handoff.read_text(encoding='utf-8-sig')
    assert (printable.count(POST_JOIN), printable.count(INCOMING_SOUND)) == (1, 1)
    assert 'S006' in printable and 'S007' in printable and 'V001' in printable and 'V002' in printable
    assert IN_JOIN not in printable
    # Check that the supplied, clean reference image for S007 survived exactly;
    # the transition never substitutes a graphic/obstruction for the B still.
    video_b = manifest['segments'][1]
    first_b = next(r for r in video_b['storyboard_declarations'] if r['shot_id'] == 'S007')
    b_ref = next(r for r in video_b['references'] if r['reference_key'] == first_b['reference_key'])
    original = base/'synthetic-media'/'board_media-6.png'
    assert sha(original) == sha(out/b_ref['path'])
    assert len(list((out/'分镜板'/'V001').glob('*.txt'))) == 1
    assert len(list((out/'分镜板'/'V002').glob('*.txt'))) == 1

    # Remove an instruction from an otherwise readable handoff. Consistent
    # byte counts/file checksums alone must not pass it as the accepted plan.
    original_handoff = handoff.read_bytes()
    original_manifest = manifest_path.read_bytes()
    try:
        handoff.write_text(printable.replace(POST_JOIN,'（剪辑点遗失）'), encoding='utf-8-sig')
        asset = next(f for f in manifest['files'] if f['path'] == handoff.name)
        asset.update(size=handoff.stat().st_size, sha256=sha(handoff))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        result = cli('verify-package', out, ok=False)
        assert not result.get('passed', False)
    finally:
        handoff.write_bytes(original_handoff)
        manifest_path.write_bytes(original_manifest)
    assert cli('verify-package',out)['passed']
    return dict(stages=receipt['stages'], boards=12, edges=11, segments=len(prompts),
                distinct_story_bridge=1, verified_clean_opening=True, modified_handoff_rejected=True)


class TransitionCLIAcceptance(unittest.TestCase):
    def test_planned_joins_survive_from_script_to_independent_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(18, exercise_transition_acceptance(Path(tmp))['stages'])
