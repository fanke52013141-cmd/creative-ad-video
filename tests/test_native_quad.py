import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from video_flow.contracts import FlowError
from video_flow import native_quad


class NativeQuadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.shots = [
            {'shot_id': f'SH{i:03d}', 'scene_id': 'SC001', 'composition': 'locked'}
            for i in range(1, 5)
        ]
        self.source = self.root / 'source.png'
        image = Image.new('RGBA', (80, 60))
        for index, color in enumerate(((255, 0, 0, 255), (0, 255, 0, 255),
                                       (0, 0, 255, 255), (255, 255, 0, 255))):
            image.paste(color, ((index % 2) * 40, (index // 2) * 30,
                                (index % 2 + 1) * 40, (index // 2 + 1) * 30))
        image.save(self.source)

    def tearDown(self):
        self.temp.cleanup()

    def test_task_is_minimal_and_keeps_reading_order(self):
        packet = native_quad.task('G01', self.shots[:2], style_id='STYLE-1',
                                  reference_images=['a.png', 'a.png', 'b.png'],
                                  continuity={'right_hand': 'bottle'})
        self.assertEqual(packet['reading_order'], ['SH001', 'SH002'])
        self.assertEqual(packet['reference_images'], ['a.png', 'b.png'])
        self.assertNotIn('project_history', packet)

    def test_split_maps_cells_and_rebuild_preserves_repaired_neighbours(self):
        cells = self.root / 'cells'
        manifest = native_quad.split(self.source, cells, 'G01', self.shots)
        self.assertEqual([row['shot_id'] for row in manifest['cells']],
                         ['SH001', 'SH002', 'SH003', 'SH004'])
        with Image.open(cells / 'G01-03-SH003.png') as image:
            self.assertEqual(image.getpixel((0, 0)), (0, 0, 255, 255))
        repaired = Image.new('RGBA', (40, 30), (9, 8, 7, 255))
        repaired.save(cells / 'G01-02-SH002.png')
        rebuilt = native_quad.rebuild(cells / 'G01.native-quad.json', cells, self.root / 'rebuilt.png')
        self.assertEqual(rebuilt['reused_cells'], ['SH001', 'SH002', 'SH003', 'SH004'])
        with Image.open(self.root / 'rebuilt.png') as image:
            self.assertEqual(image.getpixel((41, 1)), (9, 8, 7, 255))
            self.assertEqual(image.getpixel((1, 31)), (0, 0, 255, 255))

    def test_rejects_cross_scene_and_wrong_repair_dimensions(self):
        mixed = [*self.shots[:1], {'shot_id': 'SH002', 'scene_id': 'SC002'}]
        with self.assertRaisesRegex(FlowError, 'share one scene_id'):
            native_quad.task('G01', mixed)
        cells = self.root / 'cells'
        native_quad.split(self.source, cells, 'G01', self.shots)
        Image.new('RGBA', (10, 10)).save(cells / 'G01-01-SH001.png')
        with self.assertRaisesRegex(FlowError, 'dimensions changed'):
            native_quad.rebuild(cells / 'G01.native-quad.json', cells, self.root / 'rebuilt.png')

    def test_cli_split(self):
        shots = self.root / 'shots.json'
        shots.write_text(json.dumps(self.shots), encoding='utf-8')
        completed = subprocess.run(
            [sys.executable, '-m', 'video_flow.native_quad', 'split', '--source', str(self.source),
             '--out-dir', str(self.root / 'cli-cells'), '--group-id', 'G02', '--shots', str(shots)],
            check=True, capture_output=True, text=True)
        output = json.loads(completed.stdout)
        self.assertEqual(output['group_id'], 'G02')
        self.assertTrue((self.root / 'cli-cells' / 'G02.native-quad.json').is_file())
