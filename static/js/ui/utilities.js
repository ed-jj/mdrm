/*
 * Metadata Remote - Intelligent audio metadata editor
 * Copyright (C) 2025 Dr. William Nelson Leonard
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

/**
 * UI Utility Functions for Metadata Remote
 * General UI helpers and formatting utilities
 */

// Tag fields are auto-growing <textarea class="tag-field"> elements (so long values wrap
// and show in full); other single-line boxes are <input type="text">. Code that used to
// test for text inputs uses this so both count.
window.MetadataRemote = window.MetadataRemote || {};
window.MetadataRemote.isTextField = function(el) {
    return !!el && ((el.tagName === 'INPUT' && el.type === 'text') ||
        (el.tagName === 'TEXTAREA' && el.classList.contains('tag-field')));
};
window.MetadataRemote.TEXT_FIELDS = ':is(input[type="text"], textarea.tag-field)';

(function() {
    // Create namespace if it doesn't exist
    window.MetadataRemote = window.MetadataRemote || {};
    window.MetadataRemote.UI = window.MetadataRemote.UI || {};
    
    window.MetadataRemote.UI.Utilities = {
        /**
         * Show status message (legacy function - kept for compatibility)
         * @param {string} message - Status message
         * @param {string} type - Status type
         */
        showStatus(message, type) {
            // Legacy function - kept for compatibility but hidden - status is now hidden by CSS
            const status = document.getElementById('status');
            if (status) {
                status.textContent = message;
                status.className = `status ${type}`;
            }
            
            // For errors, also show an alert since the status element is hidden
            if (type === 'error') {
                alert(`Error: ${message}`);
            }
        },
    
        /**
         * Hide status message (legacy function - kept for compatibility)
         */
        hideStatus() {
            // Legacy function - kept for compatibility
            const status = document.getElementById('status');
            status.style.display = 'none';
        },
    
        /**
         * Enable or disable all form inputs and buttons
         * @param {boolean} enabled - Whether to enable or disable
         */
        setFormEnabled(enabled) {
            const inputs = document.querySelectorAll('#metadata-form input');
            const buttons = document.querySelectorAll('button');
            
            inputs.forEach(input => input.disabled = !enabled);
            buttons.forEach(button => {
                // Skip history panel buttons
                if (button.classList.contains('history-btn') || 
                    button.classList.contains('history-clear-btn')) {
                    return;
                }
                if (!button.classList.contains('btn-status') || !button.classList.contains('processing')) {
                    // Don't re-enable buttons that are disabled due to format restrictions
                    if (enabled && button.title && button.title.includes('does not support embedded album art')) {
                        return; // Skip re-enabling this button
                    }
                    button.disabled = !enabled;
                }
            });
            // "Delete selected tags" stays disabled while nothing is ticked
            if (enabled && window.MetadataRemote.Metadata && window.MetadataRemote.Metadata.Editor &&
                window.MetadataRemote.Metadata.Editor.updateDeleteSelectedBar) {
                window.MetadataRemote.Metadata.Editor.updateDeleteSelectedBar();
            }
        },
    
        /**
         * Get emoji icon for file format
         * @param {string} filename - The filename
         * @returns {string} Emoji character
         */
        getFormatEmoji(filename) {
            const ext = filename.split('.').pop().toLowerCase();
            const FORMAT_EMOJIS = {
                'mp3': '🎵',
                'flac': '💿',
                'm4a': '🎶',
                'm4b': '📚',
                'wav': '🌊',
                'wma': '🪟',
                'wv': '📦',
                'ogg': '🎼',
                'opus': '🎹'
            };
            return FORMAT_EMOJIS[ext] || '🎵';
        },
    
        /**
         * Get format badge HTML with visual indicators
         * @param {string} filename - The filename
         * @returns {string} HTML string for format badge
         */
        /**
         * Folder-tool status line (RG / DR / Convert / Rename). The message belongs to
         * `folder`: it's only shown while that folder is the one being browsed, and
         * clearFolderStatusIfElsewhere() removes it when you move to another folder.
         */
        setFolderStatus(text, type, folder) {
            const el = document.getElementById('replaygain-status');
            if (!el) return;
            const State = window.MetadataRemote.State;
            const current = State.currentPath || '';
            if (folder === null || folder === undefined) folder = current;
            el.dataset.folder = folder;
            if (folder !== current) return;
            el.textContent = text || '';
            el.className = 'replaygain-status' + (type ? ` ${type}` : '');
        },

        clearFolderStatusIfElsewhere(folderPath) {
            const el = document.getElementById('replaygain-status');
            if (!el || !el.textContent) return;
            if ((el.dataset.folder || '') !== (folderPath || '')) {
                el.textContent = '';
                el.className = 'replaygain-status';
            }
        },

        getFormatBadge(filename) {
            const ext = filename.split('.').pop().toUpperCase();
            const lossless = ['FLAC', 'WAV', 'WV', 'OGG', 'OPUS'];
            const limitedMetadata = ['WAV', 'WV'];
            const noAlbumArt = ['WAV', 'WV'];
            
            const isLossless = lossless.includes(ext);
            const hasLimitations = limitedMetadata.includes(ext) || noAlbumArt.includes(ext);
            
            // Check for audiobook format
            const isAudiobook = ext === 'M4B';
            
            const isImage = ['JPG', 'JPEG', 'PNG'].includes(ext);
            const kind = isImage ? 'image' : (isAudiobook ? 'audiobook' : (isLossless ? 'lossless' : 'lossy'));
            let badgeHtml = `<span class="format-badge ${kind}">${ext}</span>`;

            if (hasLimitations) {
                const limitations = [];
                if (limitedMetadata.includes(ext)) {
                    limitations.push('limited metadata');
                }
                if (noAlbumArt.includes(ext)) {
                    limitations.push('no album art');
                }
                badgeHtml += `<span class="format-badge warning" title="${limitations.join(', ')}">⚠</span>`;
            }

            return badgeHtml;
        }
    };
})();
