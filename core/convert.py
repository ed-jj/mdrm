# Metadata Remote - Intelligent audio metadata editor
# Copyright (C) 2025 Dr. William Nelson Leonard
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""
Audio details, and conversion of high-resolution FLAC files to 16-bit / 44.1 kHz.

Conversion (FLAC only; 16/44.1 and 16/48 files are left alone):
  * Resampled with the SoX resampler (soxr, very high precision) when ffmpeg
    has it, otherwise ffmpeg's own resampler with a long, steep filter.
  * Reduced to 16-bit with TPDF (triangular) dither.
  * Clipping guard: the resampled audio's peak is measured first and, only if
    it would go over full scale, the level is lowered just enough.
  * Tags and embedded pictures are copied over exactly (mutagen), the result
    is checked (decodes, 16-bit/44.1 kHz, same length), and only then does it
    replace the original. The original is moved to "<album>_originals" next
    to the album folder.
"""

import os
import re
import shutil
import subprocess

from config import logger

TARGET_RATE = 44100
TARGET_BITS = 16
KEEP = {(16, 44100), (16, 48000)}

_soxr_available = None
_PEAK_RE = re.compile(r'Peak level dB:\s*(-?inf|-?[\d.]+)')


def audio_properties(filepath):
    """Bits, sample rate, bitrate, format and size for the file details line."""
    props = {'format': os.path.splitext(filepath)[1].lstrip('.').upper(), 'bits': None,
             'sample_rate': None, 'bitrate': None, 'size': None}
    try:
        props['size'] = os.path.getsize(filepath)
        from mutagen import File as MutagenFile
        audio = MutagenFile(filepath)
        if audio is not None and getattr(audio, 'info', None) is not None:
            info = audio.info
            props['bits'] = getattr(info, 'bits_per_sample', None) or None
            props['sample_rate'] = getattr(info, 'sample_rate', None) or None
            props['bitrate'] = getattr(info, 'bitrate', None) or None
    except Exception as e:
        logger.warning(f"Could not read audio properties for {filepath}: {e}")
    return props


def needs_conversion(filepath):
    """True for FLAC files that aren't already 16-bit at 44.1 or 48 kHz."""
    if not filepath.lower().endswith('.flac'):
        return False
    props = audio_properties(filepath)
    return (props['bits'], props['sample_rate']) not in KEEP


def soxr_available():
    """Whether this ffmpeg was built with the SoX resampler."""
    global _soxr_available
    if _soxr_available is None:
        try:
            proc = subprocess.run(
                ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error',
                 '-f', 'lavfi', '-i', 'anullsrc=r=96000:cl=stereo', '-t', '0.1',
                 '-af', 'aresample=44100:resampler=soxr', '-f', 'null', '-'],
                capture_output=True, text=True, timeout=30)
            _soxr_available = proc.returncode == 0
        except Exception:
            _soxr_available = False
        logger.info(f"Conversion resampler: {'soxr' if _soxr_available else 'swr (soxr not available)'}")
    return _soxr_available


def _resampler_options():
    if soxr_available():
        return 'resampler=soxr:precision=28'
    # ffmpeg's own resampler, long Kaiser-windowed filter
    return 'resampler=swr:filter_size=256:phase_shift=14:cutoff=0.97:filter_type=kaiser:kaiser_beta=12'


def _resampled_peak_db(filepath):
    """Peak (dBFS) of the audio after resampling to 44.1 kHz, before dither."""
    cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-i', filepath,
           '-map', '0:a:0', '-vn',
           '-af', (f'aformat=sample_fmts=dbl|dblp,aresample={TARGET_RATE}:{_resampler_options()},'
                   'astats=measure_perchannel=none'),
           '-f', 'null', '-']
    proc = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    if proc.returncode != 0:
        last = (proc.stderr.strip().splitlines() or ['unknown error'])[-1]
        raise RuntimeError(f"ffmpeg failed: {last}")
    matches = _PEAK_RE.findall(proc.stderr)
    if not matches or 'inf' in matches[-1]:
        return float('-inf')
    return float(matches[-1])


def _unique_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def originals_folder(abs_folder):
    """'<album>_originals' next to the album folder."""
    folder = os.path.normpath(abs_folder)
    return os.path.join(os.path.dirname(folder), os.path.basename(folder) + '_originals')


def convert_file(filepath, originals_dir):
    """
    Convert one FLAC file to 16-bit / 44.1 kHz in place, moving the original
    into originals_dir. Returns a dict describing what was done.
    """
    from mutagen.flac import FLAC

    source = FLAC(filepath)
    before = (source.info.bits_per_sample, source.info.sample_rate)
    duration = source.info.length

    # Clipping guard: lower the level only if resampling would go over full scale
    peak_db = _resampled_peak_db(filepath)
    gain_db = 0.0
    if peak_db > -0.05:
        gain_db = -0.05 - peak_db

    folder, name = os.path.split(filepath)
    tmp = os.path.join(folder, f".{name}.mdrm-convert.flac")
    volume = f'volume={gain_db:.3f}dB,' if gain_db else ''
    cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
           '-i', filepath, '-map', '0:a:0', '-vn', '-map_metadata', '-1',
           '-af', (f'aformat=sample_fmts=dbl|dblp,{volume}'
                   f'aresample={TARGET_RATE}:{_resampler_options()}:osf=s16:dither_method=triangular'),
           '-c:a', 'flac', '-compression_level', '8', '-sample_fmt', 's16', tmp]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
        if proc.returncode != 0:
            last = (proc.stderr.strip().splitlines() or ['unknown error'])[-1]
            raise RuntimeError(f"ffmpeg failed: {last}")

        # Copy tags and pictures exactly
        result = FLAC(tmp)
        result.clear()
        if source.tags:
            for key, values in source.tags.as_dict().items():
                result[key] = values
        result.clear_pictures()
        for picture in source.pictures:
            result.add_picture(picture)
        result.save()

        # Check the result before touching the original
        check = FLAC(tmp)
        if (check.info.bits_per_sample, check.info.sample_rate) != (TARGET_BITS, TARGET_RATE):
            raise RuntimeError("converted file has the wrong format")
        if abs(check.info.length - duration) > 0.1:
            raise RuntimeError(f"length changed ({duration:.2f}s -> {check.info.length:.2f}s)")
        verify = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', tmp, '-f', 'null', '-'],
                                capture_output=True, text=True, errors='replace')
        if verify.returncode != 0 or verify.stderr.strip():
            raise RuntimeError("converted file failed a decode check")

        # Move the original away, then put the conversion in its place
        os.makedirs(originals_dir, exist_ok=True)
        original_dest = _unique_path(os.path.join(originals_dir, name))
        shutil.move(filepath, original_dest)
        try:
            os.replace(tmp, filepath)
        except Exception:
            shutil.move(original_dest, filepath)  # put the original back
            raise
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    return {'file': name, 'from': f"{before[0]}/{before[1] / 1000:g}", 'gain_db': round(gain_db, 2),
            'original': original_dest}
