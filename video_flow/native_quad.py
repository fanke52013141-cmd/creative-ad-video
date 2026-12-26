"""Native 2x2 storyboard-board helpers.

This module is deliberately separate from ``quad.py``.  ``quad.py`` builds a
review-only overview from independent opening frames.  The helpers here handle
an image generator's *actual* 2x2 result, preserve its cell mapping, and make
it possible to replace one cell without regenerating approved neighbours.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageOps

from .contracts import FlowError, require, text
from .storage import digest, write, inside

LAYOUT = 'native_quad_v1'
READING_ORDER = ('top_left', 'top_right', 'bottom_left', 'bottom_right')


def task(group_id, shots, *, style_id=None, reference_images=None, continuity=None):
    """Return a bounded generation packet for up to four contiguous shots.

    The caller owns grouping and scheduling.  A packet carries no project
    history and intentionally contains only the current shot descriptions,
    approved reference files, and the prior state needed at a group boundary.
    """
    validate_group(group_id, shots)
    refs = list(dict.fromkeys(reference_images or []))
    return {
        'type': 'native_quad_task', 'layout': LAYOUT, 'group_id': group_id,
        'reading_order': [shot['shot_id'] for shot in shots],
        'shots': list(shots), 'style_id': style_id,
        'reference_images': refs, 'previous_end_state': continuity,
        'acceptance': ['one 2x2 image', 'each shot occupies its assigned cell',
                       'no labels, captions, or action outcome shown early'],
    }


def validate_group(group_id, shots):
    require(text(group_id), 'native quad group_id required')
    require(isinstance(shots, list) and 1 <= len(shots) <= 4,
            'native quad requires one to four shots')
    ids = [shot.get('shot_id') for shot in shots if isinstance(shot, dict)]
    require(len(ids) == len(shots) and all(text(value) for value in ids) and len(set(ids)) == len(ids),
            'native quad shots need unique shot_id values')
    require(all(Path(x).name == x and not any(c in x for c in '/\\:') and x not in {'.','..'}
                for x in [group_id, *ids]), 'invalid image filename component')
    scenes = {shot.get('scene_id') for shot in shots}
    require(len(scenes) == 1 and all(text(scene) for scene in scenes),
            'native quad shots must share one scene_id')


def split(source, out_dir, group_id, shots):
    """Split a true 2x2 source image and write a reproducible cell manifest."""
    validate_group(group_id, shots)
    source, out_dir = Path(source), Path(out_dir)
    require(source.is_file(), f'native quad source missing: {source}')
    try:
        with Image.open(source) as raw:
            image = ImageOps.exif_transpose(raw).convert('RGBA')
    except (OSError, ValueError) as exc:
        raise FlowError(f'invalid native quad image: {source.name}: {exc}') from exc
    width, height = image.size
    require(width >= 4 and height >= 4 and width % 2 == 0 and height % 2 == 0,
            'native quad image dimensions must be even and at least 4px')
    out_dir.mkdir(parents=True, exist_ok=True)
    cells, half_w, half_h = [], width // 2, height // 2
    for index, shot in enumerate(shots):
        x, y = (index % 2) * half_w, (index // 2) * half_h
        filename = f'{group_id}-{index + 1:02d}-{shot["shot_id"]}.png'
        target = out_dir / filename
        image.crop((x, y, x + half_w, y + half_h)).save(target, format='PNG')
        cells.append({'cell': READING_ORDER[index], 'index': index,
                      'shot_id': shot['shot_id'], 'scene_id': shot['scene_id'],
                      'file': filename, 'sha256': digest(target),
                      'width': half_w, 'height': half_h})
    manifest = {'schema_version': '1.0', 'type': 'native_quad', 'layout': LAYOUT,
                'group_id': group_id, 'source_sha256': digest(source),
                'source_name': source.name, 'width': width, 'height': height,
                'cells': cells}
    write(out_dir / f'{group_id}.native-quad.json', manifest)
    return manifest


def rebuild(manifest_path, cells_dir, out):
    """Reassemble the approved cells after a single-cell repair.

    It requires the exact dimensions recorded during splitting so a repair
    cannot silently change the framing of its neighbours.
    """
    manifest_path, cells_dir, out = Path(manifest_path), Path(cells_dir), Path(out)
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise FlowError(f'invalid native quad manifest: {manifest_path}') from exc
    require(manifest.get('layout') == LAYOUT and isinstance(manifest.get('cells'), list),
            'not a native quad manifest')
    cells = manifest['cells']
    require(1 <= len(cells) <= 4, 'native quad manifest needs one to four cells')
    width, height = manifest.get('width'), manifest.get('height')
    require(type(width) is int and type(height) is int and width % 2 == 0 and height % 2 == 0,
            'native quad manifest has invalid dimensions')
    canvas = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    half_w, half_h = width // 2, height // 2
    for cell in cells:
        file = inside(cells_dir, cell['file'], True)
        require(file.is_file(), f'native quad cell missing: {file.name}')
        try:
            with Image.open(file) as raw:
                image = ImageOps.exif_transpose(raw).convert('RGBA')
        except (OSError, ValueError) as exc:
            raise FlowError(f'invalid native quad cell: {file.name}: {exc}') from exc
        require(image.size == (half_w, half_h),
                f'native quad cell dimensions changed: {file.name}')
        index = cell.get('index')
        require(type(index) is int and 0 <= index < 4, 'native quad cell index invalid')
        canvas.alpha_composite(image, ((index % 2) * half_w, (index // 2) * half_h))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format='PNG')
    return {'file': str(out), 'sha256': digest(out), 'width': width, 'height': height,
            'reused_cells': [cell['shot_id'] for cell in cells]}


def main():
    parser = argparse.ArgumentParser(prog='python -m video_flow.native_quad')
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('task', help='write a bounded native-quad task packet')
    make.add_argument('--group-id', required=True)
    make.add_argument('--shots', required=True, help='JSON file with one to four same-scene shots')
    make.add_argument('--out', required=True)
    make.add_argument('--style-id')
    make.add_argument('--reference-image', action='append', default=[])
    make.add_argument('--continuity', help='JSON file containing the prior group end state')
    cut = commands.add_parser('split', help='split a generated 2x2 image into mapped single frames')
    cut.add_argument('--source', required=True)
    cut.add_argument('--out-dir', required=True)
    cut.add_argument('--group-id', required=True)
    cut.add_argument('--shots', required=True)
    join = commands.add_parser('rebuild', help='reassemble mapped cells after a local repair')
    join.add_argument('--manifest', required=True)
    join.add_argument('--cells-dir', required=True)
    join.add_argument('--out', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'task':
            shots = json.loads(Path(args.shots).read_text(encoding='utf-8-sig'))
            continuity = (json.loads(Path(args.continuity).read_text(encoding='utf-8-sig'))
                          if args.continuity else None)
            result = task(args.group_id, shots, style_id=args.style_id,
                          reference_images=args.reference_image, continuity=continuity)
            write(args.out, result)
        elif args.command == 'split':
            result = split(args.source, args.out_dir, args.group_id,
                           json.loads(Path(args.shots).read_text(encoding='utf-8-sig')))
        else:
            result = rebuild(args.manifest, args.cells_dir, args.out)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (FlowError, OSError, ValueError, TypeError) as exc:
        print(json.dumps({'status': 'blocked', 'reason': str(exc)}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
