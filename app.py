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

from flask import Flask, jsonify, request, render_template, send_file, Response
import json
import os
import logging
import tempfile
import base64
import re
import urllib.parse
from pathlib import Path
import time
import hashlib
from collections import defaultdict, Counter
from datetime import datetime, timedelta
import difflib
import threading
from typing import Dict, List, Tuple, Optional, Any
import urllib.request
import urllib.error
import uuid
from dataclasses import dataclass, asdict
from enum import Enum
import subprocess
from werkzeug.middleware.proxy_fix import ProxyFix
import signal
import sys

from config import (
    MUSIC_DIR, OWNER_UID, OWNER_GID, PORT, HOST,
    AUDIO_EXTENSIONS, MIME_TYPES, FORMAT_METADATA_CONFIG,
    SHOW_HIDDEN_FILES,
    MAX_HISTORY_ITEMS, INFERENCE_CACHE_DURATION, 
    MUSICBRAINZ_RATE_LIMIT, MUSICBRAINZ_USER_AGENT,
    FIELD_THRESHOLDS, logger
)

from core.history import (
    history, ActionType, HistoryAction,
    create_metadata_action, create_batch_metadata_action,
    create_album_art_action, create_delete_field_action,
    create_field_creation_action, create_batch_field_creation_action,
    create_batch_delete_field_action, create_batch_album_art_action,
    create_batch_rename_action
)

from core.inference import inference_engine
from core.file_utils import validate_path, fix_file_ownership, get_file_format
from core.metadata.normalizer import normalize_metadata_tags, get_metadata_field_mapping
from core.metadata.reader import read_metadata, get_format_limitations
from core.metadata.writer import apply_metadata_to_file
from core.metadata.mutagen_handler import mutagen_handler, PANEL_FIELDS
from core.album_art.extractor import extract_album_art
from core.album_art.processor import detect_corrupted_album_art, fix_corrupted_album_art
from core.album_art.manager import (
    save_album_art_to_file, process_album_art_change, 
    prepare_batch_album_art_change, record_batch_album_art_history
)
from core.batch.processor import process_folder_files
from core import replaygain, spectrogram, dynamic_range, convert, renamer

app = Flask(__name__)

# Configure for reverse proxy
# This ensures Flask correctly interprets headers set by the reverse proxy
app.wsgi_app = ProxyFix(
    app.wsgi_app, 
    x_for=1,      # Trust 1 proxy for X-Forwarded-For
    x_proto=1,    # Trust 1 proxy for X-Forwarded-Proto  
    x_host=1,     # Trust 1 proxy for X-Forwarded-Host
    x_prefix=1    # Trust 1 proxy for X-Forwarded-Prefix
)

# Configure proper SIGTERM handling for graceful shutdown
def signal_handler(sig, frame):
    logger.info('Received shutdown signal, cleaning up...')
    sys.exit(0)

signal.signal(signal.SIGTERM, signal_handler)
signal.signal(signal.SIGINT, signal_handler)

@app.after_request
def add_security_headers(response):
    """Add security headers and cache-control headers"""
    # Security headers for all responses
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    
    # Content Security Policy
    csp = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "  # unsafe-inline needed for onclick handlers
        "style-src 'self' 'unsafe-inline'; "   # unsafe-inline needed for inline styles
        "img-src 'self' data: blob:; "         # data: for base64 images, blob: for album art
        "font-src 'self'; "
        "connect-src 'self'; "
        "media-src 'self'; "                    # For audio streaming
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none';"
    )
    response.headers['Content-Security-Policy'] = csp
    
    # Cache-control headers for JSON responses
    if response.mimetype == 'application/json':
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    
    return response

# =============
# HELPER FUNCTIONS
# =============

def sanitize_log_data(data):
    """Sanitize data for logging by truncating base64 image data"""
    if not isinstance(data, dict):
        return data
    
    sanitized = {}
    for key, value in data.items():
        if key == 'art' and isinstance(value, str) and value.startswith('data:image'):
            # Truncate base64 image data
            sanitized[key] = value[:50] + '...[truncated]'
        else:
            sanitized[key] = value
    return sanitized

# =============
# APP FUNCTIONS
# =============

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/health')
def health_check():
    """Health check endpoint for monitoring and load balancer checks"""
    return jsonify({
        'status': 'healthy',
        'service': 'metadata-remote',
        'version': '1.0.0',
        'timestamp': datetime.now().isoformat()
    }), 200

@app.route('/stream/<path:filepath>')
def stream_audio(filepath):
    """Stream audio file with range request support"""
    try:
        file_path = validate_path(os.path.join(MUSIC_DIR, filepath))
        
        if not os.path.exists(file_path):
            return jsonify({'error': 'File not found'}), 404
        
        file_size = os.path.getsize(file_path)
        range_header = request.headers.get('range', None)
        
        # Prepare filename for Content-Disposition header
        basename = os.path.basename(file_path)
        safe_filename = basename.encode('ascii', 'ignore').decode('ascii')
        utf8_filename = urllib.parse.quote(basename, safe='')
        
        # Get MIME type
        ext = os.path.splitext(file_path.lower())[1]
        mimetype = MIME_TYPES.get(ext, 'audio/mpeg')
        
        if range_header:
            # Parse range header
            byte_start = 0
            byte_end = file_size - 1
            
            match = re.search(r'bytes=(\d+)-(\d*)', range_header)
            if match:
                byte_start = int(match.group(1))
                if match.group(2):
                    byte_end = int(match.group(2))
            
            # Generate partial content
            def generate():
                with open(file_path, 'rb') as f:
                    f.seek(byte_start)
                    remaining = byte_end - byte_start + 1
                    chunk_size = 8192
                    
                    while remaining > 0:
                        to_read = min(chunk_size, remaining)
                        chunk = f.read(to_read)
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        yield chunk
            
            return Response(
                generate(),
                status=206,
                mimetype=mimetype,
                headers={
                    'Content-Range': f'bytes {byte_start}-{byte_end}/{file_size}',
                    'Accept-Ranges': 'bytes',
                    'Content-Length': str(byte_end - byte_start + 1),
                    'Content-Disposition': f'inline; filename="{safe_filename}"; filename*=UTF-8\'\'{utf8_filename}'
                }
            )
        else:
            # Return full file
            return send_file(file_path, mimetype=mimetype, as_attachment=False)
            
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error streaming file {filepath}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/stream/wav/<path:filepath>')
def stream_wav_transcoded(filepath):
    """Stream WavPack files as WAV for browser playback"""
    try:
        file_path = validate_path(os.path.join(MUSIC_DIR, filepath))
        
        if not os.path.exists(file_path):
            return jsonify({'error': 'File not found'}), 404
            
        # Only transcode .wv files
        if not file_path.lower().endswith('.wv'):
            return jsonify({'error': 'Not a WavPack file'}), 400
            
        # Use wvunpack to convert to WAV and stream
        process = subprocess.Popen(
            ['wvunpack', '-q', file_path, '-o', '-'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        
        # Stream the WAV output
        return Response(
            process.stdout,
            mimetype='audio/wav',
            headers={
                'Accept-Ranges': 'none',
                'Cache-Control': 'no-cache'
            }
        )
        
    except Exception as e:
        logger.error(f"Error transcoding WavPack file {filepath}: {e}")
        return jsonify({'error': str(e)}), 500

def build_tree_items(path, rel_path=''):
    """Build tree items for a directory"""
    items = []
    try:
        for item in sorted(os.listdir(path)):
            item_path = os.path.join(path, item)
            item_rel_path = os.path.join(rel_path, item) if rel_path else item
            
            if os.path.isdir(item_path):
                # Check if folder contains audio files
                has_audio = any(
                    f.lower().endswith(AUDIO_EXTENSIONS)
                    for f in os.listdir(item_path)
                    if os.path.isfile(os.path.join(item_path, f))
                )
                
                # Calculate folder size (optional - can be expensive for large folders)
                folder_size = 0
                try:
                    # Quick size calculation - only immediate audio files, not recursive
                    for f in os.listdir(item_path):
                        if os.path.isfile(os.path.join(item_path, f)) and f.lower().endswith(AUDIO_EXTENSIONS):
                            folder_size += os.path.getsize(os.path.join(item_path, f))
                except OSError:
                    folder_size = 0
                
                items.append({
                    'name': item,
                    'path': item_rel_path,
                    'type': 'folder',
                    'hasAudio': has_audio,
                    'created': os.path.getctime(item_path),
                    'size': folder_size  # Add folder size
                })
    except PermissionError:
        pass
    
    return items

@app.route('/tree/')
@app.route('/tree/<path:subpath>')
def get_tree(subpath=''):
    """Get folder tree structure"""
    try:
        current_path = validate_path(os.path.join(MUSIC_DIR, subpath))
        
        if not os.path.exists(current_path):
            return jsonify({'error': 'Path not found'}), 404
        
        items = build_tree_items(current_path, subpath)
        return jsonify({'items': items})
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error building tree: {e}")
        return jsonify({'error': str(e)}), 500


# ---------- Images in album folders (cover.jpg / folder.png ...) ----------

IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png')

def _image_path(rel):
    path = validate_path(os.path.join(MUSIC_DIR, rel))
    if not path.lower().endswith(IMAGE_EXTENSIONS):
        raise ValueError('Not an image')
    if not os.path.isfile(path):
        raise FileNotFoundError(rel)
    return path

@app.route('/image/<path:filepath>')
def get_image(filepath):
    """Serve an image file from a music folder"""
    try:
        path = _image_path(filepath)
        return send_file(path, max_age=0)
    except FileNotFoundError:
        return 'Not found', 404
    except ValueError:
        return 'Invalid path', 403

@app.route('/image-info/<path:filepath>')
def get_image_info(filepath):
    """Dimensions, size and format of an image file"""
    try:
        path = _image_path(filepath)
        from PIL import Image
        with Image.open(path) as img:
            width, height = img.size
            fmt = img.format or ''
        st = os.stat(path)
        return jsonify({'status': 'success', 'name': os.path.basename(path), 'path': filepath,
                        'width': width, 'height': height, 'format': fmt,
                        'size': st.st_size, 'mtime': int(st.st_mtime)})
    except FileNotFoundError:
        return jsonify({'error': 'File not found'}), 404
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error reading image {filepath}: {e}")
        return jsonify({'error': f'Could not read image: {e}'}), 500

def _folder_image_name(path):
    ext = os.path.splitext(path)[1].lower()
    return 'folder.png' if ext == '.png' else 'folder.jpg'

@app.route('/upload-image', methods=['POST'])
def upload_image():
    """Upload one image (jpg/png) into a music folder; a file with the same name is overwritten"""
    try:
        folder_rel = request.form.get('folderPath', '')
        upload = request.files.get('file')
        abs_folder = validate_path(os.path.join(MUSIC_DIR, folder_rel))
        if not os.path.isdir(abs_folder):
            return jsonify({'error': 'Folder not found'}), 404
        if not upload or not upload.filename:
            return jsonify({'error': 'No file'}), 400
        name = os.path.basename(upload.filename.replace('\\', '/')).strip()
        name = re.sub(r'[?:/\\*"<>|\x00-\x1f]', '_', name)
        if not name or name.startswith('.') or not name.lower().endswith(IMAGE_EXTENSIONS):
            return jsonify({'error': 'Only .jpg, .jpeg and .png images can be uploaded'}), 400

        from PIL import Image
        data = upload.read()
        try:
            import io
            with Image.open(io.BytesIO(data)) as img:
                img.verify()
                if (img.format or '').upper() not in ('JPEG', 'PNG'):
                    return jsonify({'error': 'The file is not a JPEG or PNG image'}), 400
        except Exception:
            return jsonify({'error': 'The file is not a valid image'}), 400

        dest = validate_path(os.path.join(abs_folder, name))
        existed = os.path.exists(dest)
        tmp = os.path.join(abs_folder, f'.mdrm-upload-{uuid.uuid4().hex}')
        with open(tmp, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, dest)
        fix_file_ownership(dest)
        return jsonify({'status': 'success', 'path': os.path.relpath(dest, MUSIC_DIR),
                        'overwritten': existed})
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error uploading image: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/rename-image-to-folder', methods=['POST'])
def rename_image_to_folder():
    """Rename an image to folder.jpg / folder.png (overwrite only when asked)"""
    try:
        data = request.json or {}
        path = _image_path(data.get('path', ''))
        dest = os.path.join(os.path.dirname(path), _folder_image_name(path))
        if os.path.normcase(dest) == os.path.normcase(path):
            return jsonify({'status': 'success', 'path': os.path.relpath(dest, MUSIC_DIR)})
        if os.path.exists(dest) and not data.get('overwrite'):
            return jsonify({'status': 'exists', 'name': os.path.basename(dest)}), 409
        os.replace(path, dest)
        fix_file_ownership(dest)
        return jsonify({'status': 'success', 'path': os.path.relpath(dest, MUSIC_DIR)})
    except FileNotFoundError:
        return jsonify({'error': 'File not found'}), 404
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error renaming image: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/files/<path:folder_path>')
def get_files(folder_path):
    """Get audio files in the specified folder only"""
    try:
        current_path = validate_path(os.path.join(MUSIC_DIR, folder_path))
        
        if not os.path.exists(current_path):
            return jsonify({'error': 'Path not found'}), 404
        
        files = []
        
        # List files in the directory (not subdirectories)
        for filename in sorted(os.listdir(current_path)):
            # Skip hidden files unless configured to show them
            if not SHOW_HIDDEN_FILES and filename.startswith('.'):
                continue
                
            file_path = os.path.join(current_path, filename)
            is_image = filename.lower().endswith(IMAGE_EXTENSIONS)
            if os.path.isfile(file_path) and (filename.lower().endswith(AUDIO_EXTENSIONS) or is_image):
                rel_path = os.path.relpath(file_path, MUSIC_DIR)
                
                # Get file stats for date and size
                try:
                    file_stats = os.stat(file_path)
                    file_date = int(file_stats.st_mtime)  # Modification time as Unix timestamp
                    file_size = file_stats.st_size         # Size in bytes
                except OSError:
                    # If we can't get stats, use defaults
                    file_date = 0
                    file_size = 0
                
                files.append({
                    'name': filename,
                    'path': rel_path,
                    'folder': '.',  # All files are in the current folder
                    'date': file_date,
                    'size': file_size,
                    'type': 'image' if is_image else 'audio'
                })
        
        return jsonify({'files': files})
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error getting files: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/rename', methods=['POST'])
def rename_file():
    """Rename a file"""
    try:
        data = request.json
        old_path = validate_path(os.path.join(MUSIC_DIR, data['oldPath']))
        new_name = data['newName']
        
        if not os.path.exists(old_path):
            return jsonify({'error': 'File not found'}), 404
        
        # Validate new name
        if not new_name or '/' in new_name or '\\' in new_name:
            return jsonify({'error': 'Invalid filename'}), 400
        
        # Ensure proper extension
        old_ext = os.path.splitext(old_path)[1].lower()
        if not os.path.splitext(new_name)[1].lower():
            new_name += old_ext
        
        # Build new path
        new_path = os.path.join(os.path.dirname(old_path), new_name)
        
        # Check if target exists
        if os.path.exists(new_path) and new_path != old_path:
            return jsonify({'error': 'File already exists'}), 400
        
        # Rename file
        os.rename(old_path, new_path)
        fix_file_ownership(new_path)
        
        # Update all history references to use the new filename
        history.update_file_references(old_path, new_path)
        
        # Return new relative path
        new_rel_path = os.path.relpath(new_path, MUSIC_DIR)
        return jsonify({'status': 'success', 'newPath': new_rel_path})
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error renaming file: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/rename-folder', methods=['POST'])
def rename_folder():
    """Rename a folder and update all associated paths"""
    try:
        data = request.json
        old_path = validate_path(os.path.join(MUSIC_DIR, data['oldPath']))
        new_name = data['newName']
        
        if not os.path.exists(old_path):
            return jsonify({'error': 'Folder not found'}), 404
        
        if not os.path.isdir(old_path):
            return jsonify({'error': 'Path is not a folder'}), 400
        
        # Validate new name
        if not new_name or '/' in new_name or '\\' in new_name:
            return jsonify({'error': 'Invalid folder name'}), 400
        
        # Additional validation for special characters
        invalid_chars = '<>:"|?*'
        if any(char in new_name for char in invalid_chars):
            return jsonify({'error': 'Folder name contains invalid characters'}), 400
        
        # Check length
        if len(new_name) > 255:
            return jsonify({'error': 'Folder name too long'}), 400
        
        # Check reserved names (Windows compatibility)
        reserved_names = ['CON', 'PRN', 'AUX', 'NUL'] + \
                        [f'COM{i}' for i in range(1, 10)] + \
                        [f'LPT{i}' for i in range(1, 10)]
        if new_name.upper() in reserved_names:
            return jsonify({'error': 'Reserved folder name'}), 400
        
        # Build new path
        parent_dir = os.path.dirname(old_path)
        new_path = os.path.join(parent_dir, new_name)
        
        # Check if target exists
        if os.path.exists(new_path) and new_path != old_path:
            return jsonify({'error': 'Folder already exists'}), 400
        
        # Get all files in the folder recursively before rename
        old_files = []
        for root, dirs, files in os.walk(old_path):
            for file in files:
                if file.lower().endswith(AUDIO_EXTENSIONS):
                    old_files.append(os.path.join(root, file))
        
        # Rename folder
        os.rename(old_path, new_path)
        fix_file_ownership(new_path)
        
        # Update history references for all files in the renamed folder
        for old_file_path in old_files:
            # Calculate new file path
            rel_path = os.path.relpath(old_file_path, old_path)
            new_file_path = os.path.join(new_path, rel_path)
            history.update_file_references(old_file_path, new_file_path)
        
        # Return new relative path with consistent response format
        new_rel_path = os.path.relpath(new_path, MUSIC_DIR)
        return jsonify({'status': 'success', 'newPath': new_rel_path})
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except OSError as e:
        if e.errno == 13:  # Permission denied
            return jsonify({'error': 'Permission denied'}), 403
        elif e.errno == 28:  # No space left
            return jsonify({'error': 'Insufficient space'}), 507
        else:
            return jsonify({'error': f'System error: {str(e)}'}), 500
    except Exception as e:
        logger.error(f"Error renaming folder: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/metadata/<path:filename>')
def get_metadata(filename):
    """Get metadata for a file"""
    try:
        filepath = validate_path(os.path.join(MUSIC_DIR, filename))
        
        # Get standard fields (for compatibility)
        standard_fields = read_metadata(filepath)
        
        # Get only existing standard fields
        existing_standard_fields = mutagen_handler.read_existing_metadata(filepath)
        
        # Discover all fields
        all_fields = mutagen_handler.discover_all_metadata(filepath)
        
        # Values of the permanent panel fields (RATING, LABEL, ...) and the
        # keys they were found under (so the UI can keep them out of the
        # extended fields list)
        panel_fields = mutagen_handler.get_panel_fields(filepath, all_fields)
        
        # Get album art
        art = extract_album_art(filepath)
        standard_fields['hasArt'] = bool(art)
        standard_fields['art'] = art
        
        # Get format limitations
        base_format = standard_fields.get('base_format', '')
        format_limitations = get_format_limitations(base_format)
        
        # Merge standard fields with discovered fields
        # Standard fields take precedence for display
        response_data = {
            'status': 'success',
            'filename': os.path.basename(filepath),
            'file_path': filename,
            'standard_fields': standard_fields,  # Existing 9 fields (with empty values for compatibility)
            'existing_standard_fields': existing_standard_fields,  # Only fields that actually exist
            'all_fields': all_fields,            # All discovered fields
            'panel_fields': panel_fields,        # Permanent panel fields
            'audio_props': convert.audio_properties(filepath),  # bits / sample rate / size line
            'album_art_data': art,
            'formatLimitations': format_limitations
        }
        
        # For backward compatibility, also include standard fields at root level
        response_data.update(standard_fields)
        
        return jsonify(response_data)
        
    except FileNotFoundError:
        return jsonify({'error': 'File not found'}), 404
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error reading metadata for {filename}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/metadata/<path:filename>', methods=['POST'])
def set_metadata(filename):
    """Set metadata for a file"""
    try:
        filepath = validate_path(os.path.join(MUSIC_DIR, filename))
        
        if not os.path.exists(filepath):
            return jsonify({'error': 'File not found'}), 404
        
        data = request.json
        
        # Get current metadata before changes using the correct method for OGG/OPUS
        current_metadata = read_metadata(filepath)
        
        # Separate metadata from special operations
        metadata_tags = {k: v for k, v in data.items() if k not in ['art', 'removeArt']}
        
        # Process album art changes
        has_art_change, art_data, remove_art = process_album_art_change(filepath, data, current_metadata)
        
        # Track individual metadata field changes
        for field, new_value in metadata_tags.items():
            old_value = current_metadata.get(field, '')
            # Normalize for comparison (space = empty)
            normalized_old = '' if old_value == ' ' else old_value
            normalized_new = '' if new_value == ' ' else new_value
            
            if normalized_old != normalized_new:
                # Determine action type
                action_type = 'clear_field' if not normalized_new and normalized_old else 'metadata_change'
                action = create_metadata_action(filepath, field, old_value, new_value, action_type)
                history.add_action(action)
        
        # Apply all changes
        if has_art_change:
            # This will apply both metadata and album art, and track art history
            save_album_art_to_file(filepath, art_data, remove_art, metadata_tags, track_history=True)
        else:
            # Just apply metadata changes without album art
            apply_metadata_to_file(filepath, metadata_tags)
        
        return jsonify({'status': 'success'})
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error setting metadata: {str(e)}")
        return jsonify({'error': str(e)}), 500


@app.route('/metadata/<path:filename>/<field_id>', methods=['DELETE'])
def delete_metadata_field(filename, field_id):
    """Delete a metadata field from a file"""
    try:
        
        # Restore forward slashes that were replaced in the frontend
        field_id = field_id.replace('__', '/')
        
        file_path = validate_path(os.path.join(MUSIC_DIR, filename))
        
        if not os.path.exists(file_path):
            return jsonify({'error': 'File not found'}), 404
        
        
        # Get current metadata for history
        current_metadata = mutagen_handler.read_metadata(file_path)
        
        all_fields = mutagen_handler.get_all_fields(file_path)
        
        # Define standard fields that are always valid for deletion
        standard_fields = ['title', 'artist', 'album', 'albumartist', 'date', 'genre', 'composer', 'track', 'disc']
        is_standard = field_id.lower() in standard_fields
        
        # Panel fields (RATING, LABEL, ...) are addressed by name - map to the actual key in this file
        if field_id.upper() in PANEL_FIELDS:
            resolved_id = mutagen_handler.resolve_panel_field_id(file_path, field_id)
            if resolved_id is None:
                return jsonify({'error': 'Field not found'}), 404
            field_id = resolved_id
        
        # Check if field exists (skip check for standard fields as they're excluded from all_fields)
        if field_id.lower() not in standard_fields and field_id not in all_fields:
            return jsonify({'error': 'Field not found'}), 404
        
        
        # Store previous value for history
        if field_id in all_fields:
            previous_value = all_fields[field_id].get('value', '')
        else:
            # For standard fields, get the value from current_metadata
            previous_value = current_metadata.get(field_id, '')
        
        # Delete the field
        success = mutagen_handler.delete_field(file_path, field_id)
        
        if success:
            # Record in history
            action = create_delete_field_action(file_path, field_id, previous_value)
            history.add_action(action)
            
            return jsonify({
                'status': 'success',
                'message': 'Field deleted successfully'
            })
        else:
            return jsonify({
                'status': 'error', 
                'error': 'Failed to delete field'
            }), 500
            
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error deleting metadata field: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/metadata/create-field', methods=['POST'])
def create_custom_field():
    """Create custom metadata fields with proper history tracking"""
    data = request.json
    
    filepath = data.get('filepath')
    field_name = data.get('field_name')
    field_value = data.get('field_value', '')
    apply_to_folder = data.get('apply_to_folder', False)
    
    
    # Validate inputs
    if not field_name or not filepath:
        logger.error(f"[create_custom_field] Missing required fields - field_name: {field_name}, filepath: {filepath}")
        return jsonify({'status': 'error', 'message': 'Missing required fields'}), 400
    
    # Validate field name length
    if len(field_name) > 50:
        return jsonify({'status': 'error', 'message': 'Field name must be 50 characters or less'}), 400
    
    # Check for null bytes
    if '\x00' in field_name:
        return jsonify({'status': 'error', 'message': 'Field name contains invalid characters'}), 400
    
    # Sanitize field name (alphanumeric, underscore, and spaces)
    if not re.match(r'^[A-Za-z0-9_ ]+$', field_name):
        return jsonify({'status': 'error', 'message': 'Invalid field name. Only alphanumeric characters, underscores, and spaces are allowed.'}), 400
    
    try:
        if apply_to_folder:
            # Batch processing
            folder_path = os.path.dirname(os.path.join(MUSIC_DIR, filepath))
            results = {
                'status': 'success', 
                'filesCreated': 0, 
                'filesUpdated': 0, 
                'errors': []
            }
            
            # Collect files by operation type
            files_to_create = []
            files_to_update = []
            create_values = {}
            
            # Get all audio files in folder
            audio_files = []
            for filename in os.listdir(folder_path):
                file_path = os.path.join(folder_path, filename)
                if os.path.isfile(file_path) and filename.lower().endswith(AUDIO_EXTENSIONS):
                    audio_files.append(file_path)
            
            # Check each file and categorize
            for file_path in audio_files:
                try:
                    # Check if field exists (case-insensitive for some formats)
                    existing_metadata = mutagen_handler.read_existing_metadata(file_path)
                    all_discovered = mutagen_handler.discover_all_metadata(file_path)
                    
                    field_exists = (field_name in existing_metadata or 
                                  field_name.upper() in existing_metadata or
                                  field_name in all_discovered or
                                  field_name.upper() in all_discovered)
                    
                    # Determine appropriate value to write
                    value_to_write = field_value
                    if not value_to_write:
                        from core.file_utils import get_file_format
                        _, _, base_format = get_file_format(file_path)
                        if base_format not in ['flac', 'ogg', 'opus']:
                            value_to_write = ' '
                    
                    if field_exists:
                        # Get existing value for history
                        old_value = (existing_metadata.get(field_name) or 
                                   existing_metadata.get(field_name.upper()) or
                                   all_discovered.get(field_name, {}).get('value') or
                                   all_discovered.get(field_name.upper(), {}).get('value') or '')
                        
                        # Track as update
                        action = create_metadata_action(file_path, field_name, old_value, value_to_write)
                        history.add_action(action)
                        files_to_update.append(file_path)
                    else:
                        # Track for batch creation
                        files_to_create.append(file_path)
                        create_values[file_path] = value_to_write
                    
                    # Write the field
                    success = mutagen_handler.write_custom_field(file_path, field_name, value_to_write)
                    if success:
                        if field_exists:
                            results['filesUpdated'] += 1
                        else:
                            results['filesCreated'] += 1
                    else:
                        results['errors'].append(f"{os.path.basename(file_path)}: Failed to write field")
                        
                except Exception as e:
                    results['errors'].append(f"{os.path.basename(file_path)}: {str(e)}")
            
            # Create batch history action for new fields
            if files_to_create:
                batch_action = create_batch_field_creation_action(files_to_create, field_name, create_values)
                history.add_action(batch_action)
            
            # Determine overall status and message
            total_processed = results['filesCreated'] + results['filesUpdated']
            if total_processed == 0:
                results['status'] = 'error'
                results['message'] = 'No files were processed'
            elif results['errors']:
                results['status'] = 'partial'
                results['message'] = f"Created in {results['filesCreated']} files, updated in {results['filesUpdated']} files, {len(results['errors'])} errors"
            else:
                results['message'] = f"Created in {results['filesCreated']} files, updated in {results['filesUpdated']} files"
            
            return jsonify(results)
            
        else:
            # Single file processing
            full_path = validate_path(os.path.join(MUSIC_DIR, filepath))
            
            # Check if field already exists
            existing_metadata = mutagen_handler.read_existing_metadata(full_path)
            all_discovered = mutagen_handler.discover_all_metadata(full_path)
            
            field_exists = (field_name in existing_metadata or 
                          field_name.upper() in existing_metadata or
                          field_name in all_discovered or
                          field_name.upper() in all_discovered)
            
            
            # Handle empty values appropriately
            value_to_write = field_value
            if not value_to_write:
                from core.file_utils import get_file_format
                _, _, base_format = get_file_format(full_path)
                if base_format not in ['flac', 'ogg', 'opus']:
                    value_to_write = ' '
            
            # Write the field
            success = mutagen_handler.write_custom_field(full_path, field_name, value_to_write)
            
            if success:
                if field_exists:
                    # Track as update
                    old_value = (existing_metadata.get(field_name) or 
                               existing_metadata.get(field_name.upper()) or
                               all_discovered.get(field_name, {}).get('value') or
                               all_discovered.get(field_name.upper(), {}).get('value') or '')
                    
                    # Determine the correct field identifier for history
                    history_field_name = field_name
                    from core.file_utils import get_file_format
                    _, _, base_format = get_file_format(full_path)
                    if base_format in ['mp3', 'wav']:
                        frame_id = mutagen_handler.normalize_field_name(field_name)
                        if frame_id:
                            history_field_name = frame_id
                    
                    action = create_metadata_action(full_path, history_field_name, old_value, value_to_write, 'metadata_change')
                    history.add_action(action)
                    
                    return jsonify({
                        'status': 'success',
                        'message': f"Field '{field_name}' updated successfully"
                    })
                else:
                    # Track as creation
                    # Determine the correct field identifier for history
                    history_field_name = field_name
                    from core.file_utils import get_file_format
                    _, _, base_format = get_file_format(full_path)
                    if base_format in ['mp3', 'wav']:
                        frame_id = mutagen_handler.normalize_field_name(field_name)
                        if frame_id:
                            history_field_name = frame_id
                    
                    action = create_field_creation_action(full_path, history_field_name, value_to_write)
                    history.add_action(action)
                    
                    return jsonify({
                        'status': 'success',
                        'message': f"Field '{field_name}' created successfully"
                    })
            else:
                return jsonify({
                    'status': 'error',
                    'message': 'Failed to create field'
                }), 500
                
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error creating custom field: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/apply-art-to-folder', methods=['POST'])
def apply_art_to_folder():
    """Apply album art to all audio files in a folder"""
    data = request.json
    folder_path = data.get('folderPath', '')
    art_data = data.get('art')
    
    if not art_data:
        return jsonify({'error': 'No album art provided'}), 400
    
    # Get list of audio files
    abs_folder_path = validate_path(os.path.join(MUSIC_DIR, folder_path) if folder_path else MUSIC_DIR)
    audio_files = []
    for filename in os.listdir(abs_folder_path):
        file_path = os.path.join(abs_folder_path, filename)
        if os.path.isfile(file_path) and filename.lower().endswith(AUDIO_EXTENSIONS):
            audio_files.append(file_path)
    
    # Prepare for batch changes
    file_changes = prepare_batch_album_art_change(folder_path, art_data, audio_files)
    
    def apply_art(file_path):
        apply_metadata_to_file(file_path, {}, art_data)
    
    # Use process_folder_files to handle the batch operation
    response = process_folder_files(folder_path, apply_art, "updated with album art")
    
    # Check if it's a successful response by examining the response data
    if response.status_code == 200:
        response_data = response.get_json()
        if response_data.get('status') in ['success', 'partial']:
            # Record batch changes in history
            record_batch_album_art_history(folder_path, art_data, file_changes)
    
    return response

@app.route('/apply-field-to-folder', methods=['POST'])
def apply_field_to_folder():
    """Apply a specific metadata field to all audio files in a folder"""
    data = request.json
    folder_path = data.get('folderPath', '')
    field = data.get('field')
    value = data.get('value', '').strip()
    
    if not field:
        return jsonify({'error': 'No field specified'}), 400
    
    # Collect current values and categorize files
    file_changes = []
    files_to_create = []
    create_values = {}
    abs_folder_path = validate_path(os.path.join(MUSIC_DIR, folder_path) if folder_path else MUSIC_DIR)
    
    for filename in os.listdir(abs_folder_path):
        file_path = os.path.join(abs_folder_path, filename)
        if os.path.isfile(file_path) and filename.lower().endswith(AUDIO_EXTENSIONS):
            try:
                # Check if field exists using both methods
                existing_metadata = mutagen_handler.read_existing_metadata(file_path)
                all_discovered = mutagen_handler.discover_all_metadata(file_path)
                
                # Check all case variations
                field_lower = field.lower()
                field_upper = field.upper()
                
                # For standard fields, check exact match
                field_exists = (field in existing_metadata or 
                              field_lower in existing_metadata or
                              field_upper in existing_metadata or
                              field in all_discovered or
                              field_lower in all_discovered or
                              field_upper in all_discovered)
                
                # For custom fields, also check format-specific representations with case variations
                if not field_exists and field.lower() not in ['title', 'artist', 'album', 'albumartist', 'date', 'genre', 'track', 'disc', 'composer']:
                    # Check if any discovered field matches case-insensitively
                    for discovered_field in all_discovered.keys():
                        # For format-specific fields, extract the actual field name
                        actual_field_name = discovered_field
                        if discovered_field.startswith('TXXX:'):
                            actual_field_name = discovered_field[5:]
                        elif discovered_field.startswith('WM/'):
                            actual_field_name = discovered_field[3:]
                        elif discovered_field.startswith('----:com.apple.iTunes:'):
                            actual_field_name = discovered_field[22:]
                        
                        # Case-insensitive comparison
                        if actual_field_name.lower() == field.lower():
                            field_exists = True
                            break
                
                if field_exists:
                    # Get existing value for update tracking
                    old_value = (existing_metadata.get(field) or 
                               existing_metadata.get(field.upper()) or
                               all_discovered.get(field, {}).get('value') or
                               all_discovered.get(field.upper(), {}).get('value') or '')
                    file_changes.append((file_path, old_value, value))
                else:
                    # Track for creation
                    files_to_create.append(file_path)
                    create_values[file_path] = value
            except:
                pass
    
    def apply_field(file_path):
        apply_metadata_to_file(file_path, {field: value})
    
    response = process_folder_files(folder_path, apply_field, f"updated with {field}")
    
    # Check if it's a successful response by examining the response data
    if response.status_code == 200:
        response_data = response.get_json()
        if response_data.get('status') in ['success', 'partial']:
            # Add appropriate history actions
            if file_changes:
                # Add batch metadata action for updates
                action = create_batch_metadata_action(folder_path, field, value, file_changes)
                history.add_action(action)
            
            if files_to_create:
                # Add batch field creation action for new fields
                batch_action = create_batch_field_creation_action(files_to_create, field, create_values)
                history.add_action(batch_action)
    
    return response

@app.route('/delete-field-from-folder', methods=['POST'])
def delete_field_from_folder():
    """Delete a metadata field from all audio files in a folder"""
    data = request.json
    folder_path = data.get('folderPath', '')
    field_id = data.get('fieldId')
    
    if not field_id:
        return jsonify({'error': 'No field specified'}), 400
    
    try:
        # Collect current values for history
        file_changes = []
        files_skipped = 0
        abs_folder_path = validate_path(os.path.join(MUSIC_DIR, folder_path) if folder_path else MUSIC_DIR)
        
        # Pre-scan files to check which have the field
        for filename in os.listdir(abs_folder_path):
            file_path = os.path.join(abs_folder_path, filename)
            if os.path.isfile(file_path) and filename.lower().endswith(AUDIO_EXTENSIONS):
                try:
                    # Check file permissions first
                    if not os.access(file_path, os.W_OK):
                        raise PermissionError(f"No write permission for {filename}")
                    
                    all_fields = mutagen_handler.get_all_fields(file_path)
                    metadata = mutagen_handler.read_metadata(file_path)
                    
                    # Panel fields are addressed by name - look up the actual key in this file
                    file_field_id = field_id
                    if field_id.upper() in PANEL_FIELDS:
                        file_field_id = mutagen_handler.resolve_panel_field_id(file_path, field_id) or ''
                    
                    # PRIV frames: same owner in each file (their binary data differs)
                    if field_id.startswith('PRIV:'):
                        matches = mutagen_handler.find_priv_keys(list(all_fields.keys()), field_id)
                        file_field_id = matches[0] if matches else ''

                    # Check if field exists
                    if file_field_id and (file_field_id in all_fields or file_field_id in metadata):
                        old_value = all_fields.get(file_field_id, {}).get('value', '') or metadata.get(file_field_id, '')
                        file_changes.append((file_path, old_value))
                    else:
                        files_skipped += 1
                except PermissionError:
                    # Re-raise permission errors to be caught by process_folder_files
                    raise
                except Exception as e:
                    logger.warning(f"Error pre-scanning {filename}: {str(e)}")
                    continue
        
        # Process deletions
        def delete_field_from_file(file_path):
            return mutagen_handler.delete_field(file_path, field_id)
        
        response = process_folder_files(folder_path, delete_field_from_file, f"deleted field {field_id}")
        
        # Add skipped files count to response
        if response.status_code == 200:
            response_data = response.get_json()
            response_data['filesSkipped'] = files_skipped
            
            # Record in history if successful
            if response_data.get('status') in ['success', 'partial'] and file_changes:
                action = create_batch_delete_field_action(folder_path, field_id, file_changes)
                history.add_action(action)
            
            return jsonify(response_data)
        
        return response
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error in batch field deletion: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/capabilities')
def get_capabilities():
    """Optional features available on this server (depend on the installed ffmpeg)"""
    return jsonify({'spectrogram': spectrogram.is_supported()})

@app.route('/spectrogram/<path:filepath>')
def spectrogram_page(filepath):
    """Page showing the spectrogram of one file (opened in its own tab)"""
    try:
        file_path = validate_path(os.path.join(MUSIC_DIR, filepath))
        if not os.path.isfile(file_path):
            return 'File not found', 404
        return render_template('spectrogram.html',
                               filename=os.path.basename(file_path),
                               filepath=filepath,
                               info=spectrogram.audio_info(file_path),
                               supported=spectrogram.is_supported())
    except ValueError:
        return 'Invalid path', 403

@app.route('/spectrogram-image/<path:filepath>')
def spectrogram_image(filepath):
    """Spectrogram PNG. Query: w, h (plot size), fscale (lin|log), mode (combined|separate), legend (1|0)"""
    try:
        file_path = validate_path(os.path.join(MUSIC_DIR, filepath))
        if not os.path.isfile(file_path):
            return jsonify({'error': 'File not found'}), 404
        if not spectrogram.is_supported():
            return jsonify({'error': 'Spectrograms need ffmpeg with the showspectrumpic filter'}), 501
        width, height, fscale, mode, legend = spectrogram.normalise_options(
            request.args.get('w'), request.args.get('h'),
            request.args.get('fscale'), request.args.get('mode'),
            request.args.get('legend', '1'))
        png = spectrogram.render(file_path, width, height, fscale, mode, legend)
        response = Response(png, mimetype='image/png')
        response.headers['Cache-Control'] = 'private, max-age=3600'
        return response
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error rendering spectrogram for {filepath}: {e}")
        return jsonify({'error': str(e)}), 500

def list_folder_audio_files(abs_folder_path):
    """Audio files directly inside a folder (not subfolders), sorted by name"""
    audio_files = []
    for filename in sorted(os.listdir(abs_folder_path)):
        if filename.startswith('.') and not SHOW_HIDDEN_FILES:
            continue
        file_path = os.path.join(abs_folder_path, filename)
        if os.path.isfile(file_path) and filename.lower().endswith(AUDIO_EXTENSIONS):
            audio_files.append(file_path)
    return audio_files

@app.route('/delete-art-from-folder', methods=['POST'])
def delete_art_from_folder():
    """Delete embedded album art from all audio files in a folder (not subfolders)"""
    data = request.json or {}
    folder_path = data.get('folderPath', '')

    try:
        abs_folder_path = validate_path(os.path.join(MUSIC_DIR, folder_path) if folder_path else MUSIC_DIR)
        if not os.path.isdir(abs_folder_path):
            return jsonify({'error': 'Folder not found'}), 404

        audio_files = list_folder_audio_files(abs_folder_path)
        if not audio_files:
            return jsonify({'error': 'No audio files found in folder'}), 404

        file_changes = []   # (filepath, old_art) for history
        files_skipped = 0
        errors = []

        for file_path in audio_files:
            filename = os.path.basename(file_path)
            try:
                current_art = extract_album_art(file_path)
                if not current_art:
                    files_skipped += 1
                    continue
                apply_metadata_to_file(file_path, {}, remove_art=True)
                file_changes.append((file_path, current_art))
            except Exception as e:
                logger.error(f"Error deleting album art from {filename}: {e}")
                errors.append(f"{filename}: {str(e)}")

        if file_changes:
            # Record as a batch album art action: undo restores each file's old art,
            # redo removes it again (empty new art path = remove)
            action = create_batch_album_art_action(folder_path, None, file_changes)
            folder_name = os.path.basename(folder_path) or "root"
            action.description = f"Deleted album art from {len(file_changes)} files in \"{folder_name}\""
            for filepath, old_art in file_changes:
                action.old_values[filepath] = history.save_album_art(old_art) if old_art else ''
                action.new_values[filepath] = ''
            history.add_action(action)

        if errors and not file_changes:
            return jsonify({'status': 'error', 'error': 'Failed to delete album art', 'errors': errors}), 500

        return jsonify({
            'status': 'partial' if errors else 'success',
            'filesUpdated': len(file_changes),
            'filesSkipped': files_skipped,
            'errors': errors
        })

    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error deleting album art from folder: {e}")
        return jsonify({'error': str(e)}), 500

def _write_calculated_tags(job, folder_path, results, fields, errors, label):
    """
    Write calculated tag values ({filepath: {field: value}}) using the same
    mechanism as user-created custom fields, with undoable history per field.
    Returns the number of files written without errors.
    """
    job['stage'] = 'writing'
    job['progress'] = 0
    job['total'] = len(results)

    # Per field: files where the tag already existed (updates) and new ones (creations)
    updates = {field: [] for field in fields}
    creations = {field: {} for field in fields}
    files_written = 0

    for file_path, values in results.items():
        filename = os.path.basename(file_path)
        try:
            discovered = mutagen_handler.discover_all_metadata(file_path)
            _, format_type = mutagen_handler.detect_format(file_path)
            file_ok = True
            for field in fields:
                new_value = values[field]
                existing_id, old_value = mutagen_handler.find_panel_field(field, discovered, format_type)

                # ID3: remove a differently-cased TXXX frame (e.g. 'replaygain_track_gain'
                # written by another tool) so the file doesn't end up with two copies
                if (existing_id and existing_id.startswith('TXXX:')
                        and existing_id != f'TXXX:{field}'):
                    mutagen_handler.delete_field(file_path, existing_id)

                # Same writing mechanism as user-created custom fields
                if mutagen_handler.write_custom_field(file_path, field, new_value):
                    if existing_id:
                        updates[field].append((file_path, old_value, new_value))
                    else:
                        creations[field][file_path] = new_value
                else:
                    file_ok = False
                    errors.append(f"{filename}: failed to write {field}")
            if file_ok:
                files_written += 1
        except Exception as e:
            logger.error(f"Error writing {label} tags to {filename}: {e}")
            errors.append(f"{filename}: {str(e)}")
        job['progress'] += 1

    # History (undoable per tag, like other batch field operations)
    for field in fields:
        if updates[field]:
            history.add_action(create_batch_metadata_action(
                folder_path, field, '(recalculated)', updates[field]))
        if creations[field]:
            history.add_action(create_batch_field_creation_action(
                list(creations[field].keys()), field, creations[field]))

    return files_written

def _run_replaygain_job(job, folder_path, audio_files):
    """Background job: analyse all files as one album, then write the 4 ReplayGain tags"""
    job['stage'] = 'analysing'
    job['total'] = len(audio_files)

    def on_progress(done, total):
        job['progress'] = done

    results, errors = replaygain.calculate_album(audio_files, on_progress)
    if not results:
        job['status'] = 'error'
        job['message'] = 'Analysis failed for all files'
        job['result'] = {'errors': errors}
        return

    files_written = _write_calculated_tags(job, folder_path, results, replaygain.RG_FIELDS, errors, 'ReplayGain')

    any_result = next(iter(results.values()))
    job['result'] = {
        'filesUpdated': files_written,
        'filesTotal': len(audio_files),
        'albumGain': any_result['REPLAYGAIN_ALBUM_GAIN'],
        'albumPeak': any_result['REPLAYGAIN_ALBUM_PEAK'],
        'errors': errors
    }
    job['status'] = 'done'

def _run_dynamic_range_job(job, folder_path, abs_folder_path, audio_files):
    """Background job: measure DR of every file (one album), write tags and foo_dr.txt"""
    job['stage'] = 'analysing'
    job['total'] = len(audio_files)
    job['progress'] = 0
    errors = []
    measured = []
    lock = threading.Lock()

    def work(file_path):
        try:
            result = dynamic_range.analyze_file(file_path)
            with lock:
                measured.append((file_path, result))
        except Exception as e:
            logger.error(f"DR analysis failed for {file_path}: {e}")
            with lock:
                errors.append(f"{os.path.basename(file_path)}: {e}")
        finally:
            with lock:
                job['progress'] += 1

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, min(4, os.cpu_count() or 1))) as pool:
        list(pool.map(work, audio_files))

    if not measured:
        job['status'] = 'error'
        job['message'] = 'Analysis failed for all files'
        job['result'] = {'errors': errors}
        return

    measured.sort(key=dynamic_range.sort_key)
    album_value = dynamic_range.album_dr([r for _, r in measured])
    tag_values = {
        file_path: {dynamic_range.TAG_TRACK: str(r['dr_rounded']),
                    dynamic_range.TAG_ALBUM: str(album_value)}
        for file_path, r in measured
    }
    files_written = _write_calculated_tags(
        job, folder_path, tag_values, (dynamic_range.TAG_TRACK, dynamic_range.TAG_ALBUM), errors, 'DR')

    # foo_dr.txt in the album folder, like foo_dynamic_range
    log_written = False
    try:
        log_path = os.path.join(abs_folder_path, dynamic_range.LOG_FILENAME)
        with open(log_path, 'w', encoding='utf-8') as f:
            f.write(dynamic_range.build_log(measured))
        fix_file_ownership(log_path)
        log_written = True
    except Exception as e:
        logger.error(f"Could not write {dynamic_range.LOG_FILENAME}: {e}")
        errors.append(f"{dynamic_range.LOG_FILENAME}: {e}")

    job['result'] = {
        'filesUpdated': files_written,
        'filesTotal': len(audio_files),
        'albumDR': album_value,
        'tracks': [{'file': os.path.basename(p), 'dr': r['dr_rounded']} for p, r in measured],
        'logWritten': log_written,
        'errors': errors
    }
    job['status'] = 'done'

@app.route('/dynamic-range', methods=['POST'])
def start_dynamic_range():
    """Start DR measurement for all audio files in a folder (treated as one album)"""
    data = request.json or {}
    folder_path = data.get('folderPath', '')

    try:
        abs_folder_path = validate_path(os.path.join(MUSIC_DIR, folder_path) if folder_path else MUSIC_DIR)
        if not os.path.isdir(abs_folder_path):
            return jsonify({'error': 'Folder not found'}), 404

        audio_files = list_folder_audio_files(abs_folder_path)
        if not audio_files:
            return jsonify({'error': 'No audio files found in folder'}), 404

        if replaygain.is_running():
            return jsonify({'error': 'Another calculation is already running'}), 409

        job_id = replaygain.start_job(_run_dynamic_range_job, folder_path, abs_folder_path, audio_files)
        return jsonify({'status': 'started', 'jobId': job_id, 'total': len(audio_files)})

    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error starting DR calculation: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/dynamic-range/<job_id>')
def dynamic_range_status(job_id):
    """Get progress / result of a DR job"""
    job = replaygain.get_job(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify(job)

def _run_convert_job(job, folder_path, abs_folder_path, targets):
    """Background job: convert FLAC files to 16/44.1, then recalculate ReplayGain for the folder"""
    job['stage'] = 'converting'
    job['total'] = len(targets)
    job['progress'] = 0
    errors = []
    converted = []
    originals_dir = convert.originals_folder(abs_folder_path)

    for file_path in targets:
        try:
            converted.append(convert.convert_file(file_path, originals_dir))
            fix_file_ownership(file_path)
        except Exception as e:
            logger.error(f"Conversion failed for {file_path}: {e}")
            errors.append(f"{os.path.basename(file_path)}: {e}")
        job['progress'] += 1
    if converted:
        try:
            fix_file_ownership(originals_dir)
            for entry in converted:
                fix_file_ownership(entry['original'])
        except Exception:
            pass

    # ReplayGain for the whole folder (album gain depends on every track)
    rg_result = None
    if converted:
        job['stage'] = 'analysing'
        job['progress'] = 0
        audio_files = list_folder_audio_files(abs_folder_path)
        job['total'] = len(audio_files)

        def on_progress(done, total):
            job['progress'] = done

        results, rg_errors = replaygain.calculate_album(audio_files, on_progress)
        errors.extend(rg_errors)
        if results:
            _write_calculated_tags(job, folder_path, results, replaygain.RG_FIELDS, errors, 'ReplayGain')
            rg_result = next(iter(results.values()))['REPLAYGAIN_ALBUM_GAIN']

    job['result'] = {
        'converted': len(converted),
        'requested': len(targets),
        'originalsFolder': os.path.basename(originals_dir),
        'albumGain': rg_result,
        'errors': errors
    }
    if not converted and errors:
        job['status'] = 'error'
        job['message'] = 'Conversion failed'
    else:
        job['status'] = 'done'

@app.route('/convert', methods=['POST'])
def start_convert():
    """Convert to 16-bit/44.1 kHz. Body: {path, scope: 'file'|'folder'} (path = a file in the folder)"""
    data = request.json or {}
    rel_path = data.get('path', '')
    scope = data.get('scope', 'file')

    try:
        file_path = validate_path(os.path.join(MUSIC_DIR, rel_path))
        if not os.path.isfile(file_path):
            return jsonify({'error': 'File not found'}), 404
        abs_folder_path = os.path.dirname(file_path)
        folder_path = os.path.relpath(abs_folder_path, MUSIC_DIR)
        if folder_path == '.':
            return jsonify({'error': 'Files in the top-level music folder can\'t be converted (there is nowhere to put the originals)'}), 400
        validate_path(convert.originals_folder(abs_folder_path))

        candidates = list_folder_audio_files(abs_folder_path) if scope == 'folder' else [file_path]
        flacs = [f for f in candidates if f.lower().endswith('.flac')]
        if scope == 'file' and not flacs:
            return jsonify({'error': 'Only FLAC files can be converted'}), 400
        targets = [f for f in flacs if convert.needs_conversion(f)]
        if not targets:
            return jsonify({'status': 'nothing', 'message':
                            'Already 16-bit at 44.1 or 48 kHz - nothing to convert'})

        if replaygain.is_running():
            return jsonify({'error': 'Another calculation is already running'}), 409

        job_id = replaygain.start_job(_run_convert_job, folder_path, abs_folder_path, targets)
        return jsonify({'status': 'started', 'jobId': job_id, 'total': len(targets),
                        'skipped': len(flacs) - len(targets)})

    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error starting conversion: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/convert/<job_id>')
def convert_status(job_id):
    """Get progress / result of a conversion job"""
    job = replaygain.get_job(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify(job)

@app.route('/replaygain', methods=['POST'])
def start_replaygain():
    """Start ReplayGain calculation for all audio files in a folder (treated as one album)"""
    data = request.json or {}
    folder_path = data.get('folderPath', '')

    try:
        abs_folder_path = validate_path(os.path.join(MUSIC_DIR, folder_path) if folder_path else MUSIC_DIR)
        if not os.path.isdir(abs_folder_path):
            return jsonify({'error': 'Folder not found'}), 404

        audio_files = list_folder_audio_files(abs_folder_path)
        if not audio_files:
            return jsonify({'error': 'No audio files found in folder'}), 404

        if replaygain.is_running():
            return jsonify({'error': 'Another calculation is already running'}), 409

        job_id = replaygain.start_job(_run_replaygain_job, folder_path, audio_files)
        return jsonify({'status': 'started', 'jobId': job_id, 'total': len(audio_files)})

    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error starting ReplayGain calculation: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/replaygain/<job_id>')
def replaygain_status(job_id):
    """Get progress / result of a ReplayGain job"""
    job = replaygain.get_job(job_id)
    if not job:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify(job)

# =================
# HISTORY ENDPOINTS
# =================


# ---------- Rename files from tags ----------

def _rename_read_tags(path):
    tags = read_metadata(path)
    disc_total = mutagen_handler.get_panel_fields(path).get('DISCTOTAL', {}).get('value', '')
    return tags, disc_total

def _rename_folder_from_request():
    data = request.json or {}
    folder_rel = data.get('folderPath', '')
    abs_folder = validate_path(os.path.join(MUSIC_DIR, folder_rel))
    if not os.path.isdir(abs_folder):
        raise FileNotFoundError(folder_rel)
    return folder_rel, abs_folder

@app.route('/rename-from-tags/preview', methods=['POST'])
def rename_from_tags_preview():
    """Proposed names for every audio file in a folder: [disc.]NN. Artist - Title"""
    try:
        _, abs_folder = _rename_folder_from_request()
        rows = renamer.plan(list_folder_audio_files(abs_folder), _rename_read_tags)
        return jsonify({'status': 'success', 'files': [
            {'path': os.path.relpath(r['path'], MUSIC_DIR), 'old': r['old'], 'new': r['new'],
             'status': r['status'], 'error': r.get('error')} for r in rows]})
    except FileNotFoundError:
        return jsonify({'error': 'Folder not found'}), 404
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error previewing rename: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/rename-from-tags', methods=['POST'])
def rename_from_tags():
    """Rename every audio file in a folder from its tags (undoable)"""
    try:
        folder_rel, abs_folder = _rename_folder_from_request()
        rows = renamer.plan(list_folder_audio_files(abs_folder), _rename_read_tags)
        pairs = [(r['path'], os.path.join(abs_folder, r['new'])) for r in rows if r['status'] == 'rename']
        skipped = [f"{r['old']}: {r.get('error')}" for r in rows if r['status'] in ('conflict', 'error')]
        if not pairs:
            return jsonify({'status': 'success', 'renamed': 0, 'pathMap': {}, 'errors': skipped})

        done, errors = renamer.rename_all(pairs)
        for old, new in done:
            fix_file_ownership(new)
            history.update_file_references(old, new)
        if done:
            history.add_action(create_batch_rename_action(abs_folder, done))

        return jsonify({
            'status': 'success' if not errors else ('partial' if done else 'error'),
            'renamed': len(done),
            'pathMap': {os.path.relpath(o, MUSIC_DIR): os.path.relpath(n, MUSIC_DIR) for o, n in done},
            'errors': skipped + errors
        })
    except FileNotFoundError:
        return jsonify({'error': 'Folder not found'}), 404
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error renaming from tags: {e}")
        return jsonify({'error': str(e)}), 500

def _undo_redo_batch_rename(action, to_values):
    """Move each file of a BATCH_RENAME action to the path in to_values. Returns (count, errors, pathMap)."""
    pairs = []
    for key in list(action.files):
        target = to_values.get(key)
        if target and target != key:
            pairs.append((key, target))
    done, errors = renamer.rename_all(pairs)
    for old, new in done:
        fix_file_ownership(new)
        history.update_file_references(old, new)
    path_map = {os.path.relpath(o, MUSIC_DIR): os.path.relpath(n, MUSIC_DIR) for o, n in done}
    return len(done), errors, path_map

@app.route('/history')
def get_history():
    """Get all editing history"""
    return jsonify({'actions': history.get_all_actions()})

@app.route('/history/<action_id>')
def get_history_action(action_id):
    """Get details for a specific action"""
    action = history.get_action(action_id)
    if not action:
        return jsonify({'error': 'Action not found'}), 404
    
    return jsonify(action.get_details())

@app.route('/history/<action_id>/undo', methods=['POST'])
def undo_action(action_id):
    """Undo a specific action"""
    action = history.get_action(action_id)
    if not action:
        return jsonify({'error': 'Action not found'}), 404
    
    if action.is_undone:
        return jsonify({'error': 'Action is already undone'}), 400
    
    try:
        errors = []
        files_updated = 0
        
        if action.action_type in [ActionType.METADATA_CHANGE, ActionType.CLEAR_FIELD]:
            # Undo single metadata change or field clear
            filepath = action.files[0]
            field = action.field
            old_value = action.old_values[filepath]
            
            try:
                apply_metadata_to_file(filepath, {field: old_value})
                files_updated += 1
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_METADATA:
            # Undo batch metadata changes
            for filepath in action.files:
                try:
                    old_value = action.old_values.get(filepath, '')
                    apply_metadata_to_file(filepath, {action.field: old_value})
                    files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")

        elif action.action_type in [ActionType.ALBUM_ART_CHANGE, ActionType.ALBUM_ART_DELETE]:
            # Undo album art change
            filepath = action.files[0]
            old_art_path = action.old_values[filepath]
            
            try:
                if old_art_path:
                    old_art = history.load_album_art(old_art_path)
                    if old_art:
                        apply_metadata_to_file(filepath, {}, old_art)
                    else:
                        apply_metadata_to_file(filepath, {}, remove_art=True)
                else:
                    apply_metadata_to_file(filepath, {}, remove_art=True)
                files_updated += 1
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_ALBUM_ART:
            # Undo batch album art changes
            for filepath in action.files:
                try:
                    old_art_path = action.old_values.get(filepath, '')
                    if old_art_path:
                        old_art = history.load_album_art(old_art_path)
                        if old_art:
                            apply_metadata_to_file(filepath, {}, old_art)
                        else:
                            apply_metadata_to_file(filepath, {}, remove_art=True)
                    else:
                        apply_metadata_to_file(filepath, {}, remove_art=True)
                    files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.DELETE_FIELD:
            # Undo field deletion by restoring the field
            filepath = action.files[0]
            field = action.field
            old_value = action.old_values[filepath]
            
            if field and field.startswith('PRIV:'):
                # Private binary frames aren't kept in history, so they can't be put back
                errors.append(f"{os.path.basename(filepath)}: private binary data ({field}) can't be restored")
            else:
                try:
                    apply_metadata_to_file(filepath, {field: old_value})
                    files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_DELETE_FIELD:
            # Undo batch field deletion by restoring fields
            for filepath in action.files:
                if action.field and action.field.startswith('PRIV:'):
                    errors.append(f"{os.path.basename(filepath)}: private binary data ({action.field}) can't be restored")
                    continue
                try:
                    old_value = action.old_values.get(filepath, '')
                    if old_value:
                        success = mutagen_handler.write_metadata(filepath, {action.field: old_value})
                        if success:
                            files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.CREATE_FIELD:
            # Undo field creation by deleting the field
            filepath = action.files[0]
            field = action.field
            
            try:
                success = mutagen_handler.delete_field(filepath, field)
                if success:
                    files_updated += 1
                else:
                    errors.append(f"{os.path.basename(filepath)}: Failed to delete field")
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_CREATE_FIELD:
            # Undo batch field creation
            for filepath in action.files:
                try:
                    success = mutagen_handler.delete_field(filepath, action.field)
                    if success:
                        files_updated += 1
                    else:
                        errors.append(f"{os.path.basename(filepath)}: Failed to delete field")
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")

        elif action.action_type == ActionType.BATCH_RENAME:
            n, errs, path_map = _undo_redo_batch_rename(action, action.old_values)
            files_updated += n
            errors.extend(errs)

        # Mark as undone
        action.is_undone = True
        
        # Return result
        response_data = {
            'filesUpdated': files_updated,
            'action': action.to_dict()
        }
        if action.action_type == ActionType.BATCH_RENAME:
            response_data['pathMap'] = path_map
        
        if files_updated == 0:
            response_data['status'] = 'error'
            response_data['error'] = 'No files were undone'
            response_data['errors'] = errors
            return jsonify(response_data), 500
        elif errors:
            response_data['status'] = 'partial'
            response_data['errors'] = errors
            return jsonify(response_data)
        else:
            response_data['status'] = 'success'
            return jsonify(response_data)
    
    except Exception as e:
        logger.error(f"Error undoing action {action_id}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/history/<action_id>/redo', methods=['POST'])
def redo_action(action_id):
    """Redo a previously undone action"""
    action = history.get_action(action_id)
    if not action:
        return jsonify({'error': 'Action not found'}), 404
    
    if not action.is_undone:
        return jsonify({'error': 'Action is not undone'}), 400
    
    try:
        errors = []
        files_updated = 0
        
        if action.action_type in [ActionType.METADATA_CHANGE, ActionType.CLEAR_FIELD]:
            # Redo single metadata change or field clear
            filepath = action.files[0]
            field = action.field
            new_value = action.new_values[filepath]
            
            try:
                apply_metadata_to_file(filepath, {field: new_value})
                files_updated += 1
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_METADATA:
            # Redo batch metadata changes
            for filepath in action.files:
                try:
                    new_value = action.new_values.get(filepath, '')
                    apply_metadata_to_file(filepath, {action.field: new_value})
                    files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")

        elif action.action_type in [ActionType.ALBUM_ART_CHANGE, ActionType.ALBUM_ART_DELETE]:
            # Redo album art change
            filepath = action.files[0]
            new_art_path = action.new_values[filepath]
            
            try:
                if new_art_path:
                    new_art = history.load_album_art(new_art_path)
                    if new_art:
                        apply_metadata_to_file(filepath, {}, new_art)
                    else:
                        apply_metadata_to_file(filepath, {}, remove_art=True)
                else:
                    apply_metadata_to_file(filepath, {}, remove_art=True)
                files_updated += 1
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_ALBUM_ART:
            # Redo batch album art changes
            for filepath in action.files:
                try:
                    new_art_path = action.new_values.get(filepath, '')
                    if new_art_path:
                        new_art = history.load_album_art(new_art_path)
                        if new_art:
                            apply_metadata_to_file(filepath, {}, new_art)
                        else:
                            apply_metadata_to_file(filepath, {}, remove_art=True)
                    else:
                        apply_metadata_to_file(filepath, {}, remove_art=True)
                    files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.DELETE_FIELD:
            # Redo field deletion by deleting the field again
            filepath = action.files[0]
            field = action.field
            
            try:
                mutagen_handler.delete_field(filepath, field)
                files_updated += 1
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_DELETE_FIELD:
            # Redo batch field deletion
            for filepath in action.files:
                try:
                    success = mutagen_handler.delete_field(filepath, action.field)
                    if success:
                        files_updated += 1
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.CREATE_FIELD:
            # Redo field creation
            filepath = action.files[0]
            field = action.field
            value = action.new_values[filepath]
            
            # For MP3/WAV files, reverse-map frame IDs to semantic names
            from core.file_utils import get_file_format
            _, _, base_format = get_file_format(filepath)
            
            if base_format in ['mp3', 'wav']:
                # Check if this is a frame ID that needs to be converted back
                if field in mutagen_handler.frame_to_field:
                    field = mutagen_handler.frame_to_field[field]
            
            try:
                success = mutagen_handler.write_custom_field(filepath, field, value)
                if success:
                    files_updated += 1
                else:
                    errors.append(f"{os.path.basename(filepath)}: Failed to recreate field")
            except Exception as e:
                errors.append(f"{os.path.basename(filepath)}: {str(e)}")
        
        elif action.action_type == ActionType.BATCH_CREATE_FIELD:
            # Redo batch field creation
            for filepath in action.files:
                try:
                    value = action.new_values.get(filepath, '')
                    field = action.field
                    
                    # Apply same reverse mapping for MP3/WAV files
                    from core.file_utils import get_file_format
                    _, _, base_format = get_file_format(filepath)
                    
                    if base_format in ['mp3', 'wav']:
                        if field in mutagen_handler.frame_to_field:
                            field = mutagen_handler.frame_to_field[field]
                    
                    success = mutagen_handler.write_custom_field(filepath, field, value)
                    if success:
                        files_updated += 1
                    else:
                        errors.append(f"{os.path.basename(filepath)}: Failed to recreate field")
                except Exception as e:
                    errors.append(f"{os.path.basename(filepath)}: {str(e)}")

        elif action.action_type == ActionType.BATCH_RENAME:
            n, errs, path_map = _undo_redo_batch_rename(action, action.new_values)
            files_updated += n
            errors.extend(errs)

        # Mark as not undone
        action.is_undone = False
        
        # Return result
        response_data = {
            'filesUpdated': files_updated,
            'action': action.to_dict()
        }
        if action.action_type == ActionType.BATCH_RENAME:
            response_data['pathMap'] = path_map
        
        if files_updated == 0:
            response_data['status'] = 'error'
            response_data['error'] = 'No files were redone'
            response_data['errors'] = errors
            return jsonify(response_data), 500
        elif errors:
            response_data['status'] = 'partial'
            response_data['errors'] = errors
            return jsonify(response_data)
        else:
            response_data['status'] = 'success'
            return jsonify(response_data)
    
    except Exception as e:
        logger.error(f"Error redoing action {action_id}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/history/clear', methods=['POST'])
def clear_history():
    """Clear all editing history"""
    try:
        history.clear()
        return jsonify({
            'status': 'success',
            'message': 'History cleared successfully'
        })
    except Exception as e:
        logger.error(f"Error clearing history: {e}")
        return jsonify({'error': str(e)}), 500

# ==================
# INFERENCE ENDPOINT
# ==================

@app.route('/infer/<path:filename>/<field>')
def infer_metadata_field(filename, field):
    """Infer metadata suggestions for a specific field"""
    try:
        filepath = validate_path(os.path.join(MUSIC_DIR, filename))
        
        if not os.path.exists(filepath):
            return jsonify({'error': 'File not found'}), 404
        
        # Validate field
        valid_fields = ['title', 'artist', 'album', 'albumartist', 'date', 'genre', 'track', 'disc', 'composer']
        if field not in valid_fields:
            return jsonify({'error': 'Invalid field'}), 400
        
        # Get existing metadata
        existing_metadata = read_metadata(filepath)
        
        # Get folder context (sibling files)
        folder_path = os.path.dirname(filepath)
        sibling_files = []
        try:
            for fn in os.listdir(folder_path):
                if fn.lower().endswith(AUDIO_EXTENSIONS):
                    sibling_files.append({'name': fn, 'path': os.path.join(folder_path, fn)})
        except:
            pass
        
        folder_context = {
            'files': sibling_files
        }
        
        # Run inference
        suggestions = inference_engine.infer_field(filepath, field, existing_metadata, folder_context)
        
        # Format response
        return jsonify({
            'field': field,
            'suggestions': suggestions[:5]  # Limit to top 5
        })
        
    except ValueError:
        return jsonify({'error': 'Invalid path'}), 403
    except Exception as e:
        logger.error(f"Error inferring metadata for {filename}/{field}: {e}")
        return jsonify({'error': str(e)}), 500

# Enable template auto-reloading
app.config['TEMPLATES_AUTO_RELOAD'] = True

# Application factory pattern for Gunicorn
if __name__ == '__main__':
    # This block will only run during development
    # In production, Gunicorn will import 'app' directly
    logger.warning("Running in development mode. Use Gunicorn for production!")
    app.run(host=HOST, port=PORT, debug=False)
