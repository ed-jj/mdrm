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
 * Audio Player Management for Metadata Remote
 * Handles audio playback controls and state
 */

(function() {
    window.MetadataRemote = window.MetadataRemote || {};
    window.MetadataRemote.Audio = window.MetadataRemote.Audio || {};
    
    const State = window.MetadataRemote.State;
    const UIUtils = window.MetadataRemote.UI.Utilities;
    
    const PLAY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>';
    const PAUSE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>';
    
    function formatTime(sec) {
        if (!isFinite(sec) || sec < 0) sec = 0;
        sec = Math.floor(sec);
        const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
        const ss = String(s).padStart(2, '0');
        return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
    }
    
    /**
     * Audio playback + the mini player at the bottom of the screen.
     * Playback keeps going while you browse folders / files / tags; the mini
     * player shows while a file is loaded (playing or paused) and hides when stopped.
     */
    window.MetadataRemote.Audio.Player = {
        audioPlayer: null,
        seeking: false,
        
        init(audioElement) {
            this.audioPlayer = audioElement;
            this.mini = document.getElementById('mini-player');
            this.miniPlay = document.getElementById('mini-player-play');
            this.seek = document.getElementById('mini-player-seek');
            this.timeNow = document.getElementById('mini-player-time');
            this.timeTotal = document.getElementById('mini-player-duration');
            this.nameEl = document.getElementById('mini-player-name');
            this.setupEventListeners();
        },
        
        setupEventListeners() {
            const a = this.audioPlayer;
            a.addEventListener('ended', () => this.stopPlayback());
            a.addEventListener('error', (e) => {
                if (State.currentlyPlayingFile && a.getAttribute('src')) {
                    console.error('Audio playback error:', e);
                    this.stopPlayback();
                    UIUtils.showStatus('Error playing audio file', 'error');
                }
            });
            ['play', 'playing', 'pause'].forEach(ev => a.addEventListener(ev, () => this.syncUI()));
            a.addEventListener('timeupdate', () => this.updateProgress());
            a.addEventListener('durationchange', () => this.updateProgress());
            a.addEventListener('loadedmetadata', () => this.updateProgress());
            
            if (this.miniPlay) {
                this.miniPlay.addEventListener('click', () => {
                    if (State.currentlyPlayingFile) this.togglePlayback(State.currentlyPlayingFile);
                });
            }
            if (this.seek) {
                this.seek.addEventListener('input', () => {
                    this.seeking = true;
                    const d = a.duration;
                    if (isFinite(d)) this.timeNow.textContent = formatTime(this.seek.value / 1000 * d);
                    this.paintSeek();
                });
                this.seek.addEventListener('change', () => {
                    const d = a.duration;
                    if (isFinite(d)) a.currentTime = this.seek.value / 1000 * d;
                    this.seeking = false;
                });
            }
            
            // The list is re-rendered when folders change: keep the playing row's button in sync
            const Manager = window.MetadataRemote.Files && window.MetadataRemote.Files.Manager;
            if (Manager) {
                const originalRender = Manager.renderFileList;
                const player = this;
                Manager.renderFileList = function(...args) {
                    const result = originalRender.apply(this, args);
                    player.syncUI();
                    return result;
                };
            }
        },
        
        /**
         * Play / pause a file. The same file resumes where it was paused.
         * @param {string} filepath
         * @param {HTMLElement} [button] - the list row's play button (shows a spinner while loading)
         */
        togglePlayback(filepath, button) {
            if (filepath.toLowerCase().endsWith('.wma')) {
                console.warn('WMA playback attempted but blocked');
                return;
            }
            const a = this.audioPlayer;
            
            if (State.currentlyPlayingFile === filepath && a.getAttribute('src')) {
                if (a.paused) {
                    a.play().catch(err => console.error('Error resuming audio:', err));
                } else {
                    a.pause();
                }
                return;
            }
            
            this.stopPlayback();
            State.currentlyPlayingFile = filepath;
            if (button) button.classList.add('loading');
            
            const isWavPack = filepath.toLowerCase().endsWith('.wv');
            a.src = isWavPack ? `/stream/wav/${encodeURIComponent(filepath)}` : `/stream/${encodeURIComponent(filepath)}`;
            this.showMini(filepath);
            a.play()
                .then(() => {
                    document.querySelectorAll('.play-button.loading').forEach(b => b.classList.remove('loading'));
                    this.syncUI();
                })
                .catch(err => {
                    console.error('Error playing audio:', err);
                    document.querySelectorAll('.play-button.loading').forEach(b => b.classList.remove('loading'));
                    UIUtils.showStatus('Error playing audio file', 'error');
                    this.stopPlayback();
                });
        },
        
        /** Stop playback and hide the mini player */
        stopPlayback() {
            const a = this.audioPlayer;
            if (!a) return;
            if (!a.paused) a.pause();
            a.removeAttribute('src');
            a.load();
            State.currentlyPlayingFile = null;
            document.querySelectorAll('.play-button.loading').forEach(b => b.classList.remove('loading'));
            if (this.mini) {
                this.mini.hidden = true;
                document.body.classList.remove('mini-player-open');
            }
            this.syncUI();
        },
        
        showMini(filepath) {
            if (!this.mini) return;
            this.nameEl.textContent = filepath.split('/').pop();
            this.nameEl.title = filepath;
            this.seek.value = 0;
            this.timeNow.textContent = '0:00';
            this.timeTotal.textContent = '0:00';
            this.paintSeek();
            this.mini.hidden = false;
            document.body.classList.add('mini-player-open');
        },
        
        /** Play/pause icons on the mini player and the list rows */
        syncUI() {
            const a = this.audioPlayer;
            const current = State.currentlyPlayingFile;
            const playing = !!current && a && !a.paused;
            if (this.miniPlay) {
                this.miniPlay.innerHTML = playing ? PAUSE_ICON : PLAY_ICON;
                this.miniPlay.setAttribute('aria-label', playing ? 'Pause' : 'Play');
                this.miniPlay.title = playing ? 'Pause' : 'Play';
            }
            document.querySelectorAll('#file-list li[data-filepath]').forEach(li => {
                const btn = li.querySelector('.play-button');
                if (btn) btn.classList.toggle('playing', playing && li.dataset.filepath === current);
            });
        },
        
        updateProgress() {
            const a = this.audioPlayer;
            if (!this.seek || this.seeking) return;
            const d = a.duration;
            this.timeTotal.textContent = formatTime(d);
            this.timeNow.textContent = formatTime(a.currentTime);
            this.seek.value = isFinite(d) && d > 0 ? Math.round(a.currentTime / d * 1000) : 0;
            this.paintSeek();
        },
        
        /** Filled part of the seek bar (range inputs can't style that part in every browser) */
        paintSeek() {
            if (this.seek) this.seek.style.setProperty('--progress', `${this.seek.value / 10}%`);
        }
    };
})();
