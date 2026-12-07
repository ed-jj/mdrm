"""
Rename the audio files of a folder from their tags:

    [disc.]NN. Artist - Title.ext

- Disc number only when the total discs tag has a value (DISCTOTAL / TOTALDISCS,
  or the "/n" part of the disc number), even if it is 1.
- Track number with a leading zero; left out when missing.
- Track artist (not album artist), "Unknown Artist" when missing.
- Title cut to 30 characters, "Unknown Title" when missing.
- Characters Windows doesn't allow in file names are replaced with "_".
"""
import os
import re
import uuid
import logging

logger = logging.getLogger(__name__)

TITLE_MAX = 30
_INVALID = re.compile(r'[?:/\\*"<>|\x00-\x1f]')


def sanitize(text):
    return _INVALID.sub('_', text).strip()


def _number(value):
    """'3' -> 3, '03/12' -> 3, '' -> None"""
    m = re.match(r'\s*(\d+)', str(value or ''))
    return int(m.group(1)) if m else None


def _total(value):
    """'3/12' -> '12', '3' -> ''"""
    m = re.match(r'\s*\d*\s*/\s*(\d+)', str(value or ''))
    return m.group(1) if m else ''


def build_name(filename, tags, disc_total):
    """New file name for one file. tags: dict with title, artist, track, disc."""
    ext = os.path.splitext(filename)[1]
    artist = sanitize(str(tags.get('artist') or '')) or 'Unknown Artist'
    title = str(tags.get('title') or '').strip()
    title = sanitize(title[:TITLE_MAX]).rstrip(' .') if title else ''
    title = title or 'Unknown Title'

    track = _number(tags.get('track'))
    disc = _number(tags.get('disc'))
    total = str(disc_total or '').strip() or _total(tags.get('disc'))

    prefix = ''
    if track is not None:
        prefix = f'{track:02d}. '
        if disc is not None and total:
            prefix = f'{disc}.{prefix}'
    return f'{prefix}{artist} - {title}{ext}'


def plan(files, read_tags):
    """
    Work out the renames for a list of absolute paths.
    read_tags(path) -> (tags dict, disc_total str)
    Returns a list of {path, old, new, status} with status 'rename', 'same',
    'conflict' or 'error'.
    """
    rows = []
    for path in files:
        old = os.path.basename(path)
        try:
            tags, disc_total = read_tags(path)
            new = build_name(old, tags, disc_total)
            rows.append({'path': path, 'old': old, 'new': new,
                         'status': 'same' if new == old else 'rename'})
        except Exception as e:
            logger.error(f'Rename: could not read tags of {path}: {e}')
            rows.append({'path': path, 'old': old, 'new': old, 'status': 'error', 'error': str(e)})

    # Two files ending up with the same name, or a name taken by a file that isn't being renamed
    folder_names = {}
    if files:
        folder = os.path.dirname(files[0])
        folder_names = {n.lower() for n in os.listdir(folder)}
    moving_away = {r['old'].lower() for r in rows if r['status'] == 'rename'}
    targets = {}
    for r in rows:
        targets.setdefault(r['new'].lower(), []).append(r)
    for r in rows:
        if r['status'] != 'rename':
            continue
        key = r['new'].lower()
        if len(targets[key]) > 1:
            r['status'] = 'conflict'
            r['error'] = 'Another file would get the same name'
        elif key in folder_names and key not in moving_away and key != r['old'].lower():
            r['status'] = 'conflict'
            r['error'] = 'A file with this name already exists'
    return rows


def rename_all(pairs):
    """
    Rename [(old_abs, new_abs), ...] safely even when names swap or chain:
    everything is first moved to a temporary name, then to its final name.
    Returns (done [(old, new)], errors [str]).
    """
    staged = []
    errors = []
    for old, new in pairs:
        tmp = os.path.join(os.path.dirname(old), f'.mdrm-rename-{uuid.uuid4().hex}{os.path.splitext(old)[1]}')
        try:
            os.rename(old, tmp)
            staged.append((old, tmp, new))
        except OSError as e:
            errors.append(f'{os.path.basename(old)}: {e}')
    done = []
    for old, tmp, new in staged:
        try:
            if os.path.exists(new):
                raise OSError('target already exists')
            os.rename(tmp, new)
            done.append((old, new))
        except OSError as e:
            errors.append(f'{os.path.basename(old)}: {e}')
            try:
                os.rename(tmp, old)
            except OSError:
                errors.append(f'{os.path.basename(old)}: left as {os.path.basename(tmp)}')
    return done, errors
