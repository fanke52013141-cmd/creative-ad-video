"""Decode media and verify file identity; visual review remains independent."""
from pathlib import Path
from PIL import Image, ImageOps, UnidentifiedImageError
from .contracts import FlowError, require
from .storage import inside, digest


def parse_size(size):
    try:
        width, height = map(int, str(size).lower().split('x'))
    except (AttributeError, TypeError, ValueError) as exc:
        raise FlowError(f'invalid image size spec: {size}') from exc
    require(width > 0 and height > 0, f'invalid image dimensions: {size}')
    return width, height


def normalize_image(source, dest, size, *, fit='cover', min_side=128):
    """Decode any supported image and fit/pad it cleanly into an exact target PNG."""
    source, dest = Path(source), Path(dest)
    require(source.is_file(), f'source image missing: {source}')
    require(fit in ('exact', 'cover', 'contain'), f'unknown image_fit mode: {fit}')
    expected_w, expected_h = parse_size(size)
    try:
        with Image.open(source) as raw:
            raw.verify()
        with Image.open(source) as raw:
            raw.load()
            img = ImageOps.exif_transpose(raw)
            orig_w, orig_h = img.size
            orig_fmt = (raw.format or '').lower()
            require(orig_w > 0 and orig_h > 0, 'media dimensions must be positive')
            if fit == 'exact':
                require(orig_fmt == 'png' and source.suffix.lower() == '.png', 'media must be a decoded PNG')
                require((orig_w, orig_h) == (expected_w, expected_h), 'image dimensions differ from task size')
                dest.parent.mkdir(parents=True, exist_ok=True)
                if source.resolve() != dest.resolve():
                    dest.write_bytes(source.read_bytes())
                return {'width': orig_w, 'height': orig_h, 'original_width': orig_w, 'original_height': orig_h,
                        'normalized': False, 'format': 'png', 'sha256': digest(dest)}
            require(min(orig_w, orig_h) >= min_side, f'source image too small ({orig_w}x{orig_h}) for production normalization')
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGB')
            resample = getattr(Image, 'Resampling', Image).LANCZOS
            changed = (orig_w, orig_h) != (expected_w, expected_h) or orig_fmt != 'png'
            if (orig_w, orig_h) != (expected_w, expected_h):
                if fit == 'cover':
                    img = ImageOps.fit(img, (expected_w, expected_h), method=resample, centering=(0.5, 0.5))
                else:
                    bg = (0, 0, 0, 255) if img.mode == 'RGBA' else (0, 0, 0)
                    img = ImageOps.pad(img, (expected_w, expected_h), method=resample, color=bg, centering=(0.5, 0.5))
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, format='PNG')
            return {'width': expected_w, 'height': expected_h, 'original_width': orig_w, 'original_height': orig_h,
                    'normalized': changed, 'fit': fit, 'format': 'png', 'sha256': digest(dest)}
    except FlowError:
        raise
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        raise FlowError(f'invalid image {source.name}: {exc}') from exc


def inspect_image(run, row):
    path = inside(run, row['file'], True)
    require(digest(path) == row['sha256'], 'media file hash mismatch')
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            image.load()
            width, height, fmt = image.width, image.height, image.format.lower()
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        raise FlowError(f'invalid image {row["file"]}: {exc}') from exc
    require(Path(path).suffix.lower() == '.png' and fmt == 'png', 'media must be a decoded PNG')
    require(width > 0 and height > 0, 'media dimensions must be positive')
    return {'width': width, 'height': height, 'format': fmt}
