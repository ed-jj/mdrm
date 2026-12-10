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
 * Convert 16/44.1: converts FLAC files to 16-bit / 44.1 kHz (files that are
 * already 16/44.1 or 16/48 are left alone). Originals are moved to a folder
 * named "<album>_originals" next to the album folder, then ReplayGain is
 * recalculated for the folder.
 */

(function() {
    window.MetadataRemote = window.MetadataRemote || {};
    window.MetadataRemote.Metadata = window.MetadataRemote.Metadata || {};

    const State = window.MetadataRemote.State;
    const ButtonStatus = window.MetadataRemote.UI.ButtonStatus;

    const POLL_INTERVAL = 800;
    let running = false;

    // Status text belongs to the folder it was about: it is hidden when you move to another folder
    let statusFolder = null;
    function setStatus(text, type) {
        window.MetadataRemote.UI.Utilities.setFolderStatus(text, type, statusFolder);
    }

    const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

    async function request(url, options) {
        const res = await fetch(url, Object.assign({ credentials: 'same-origin' }, options || {}));
        let data = {};
        try { data = await res.json(); } catch (e) { /* not JSON */ }
        if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
        return data;
    }

    window.MetadataRemote.Metadata.Convert = {
        showChoice() {
            if (!State.currentFile || running) return;
            const choice = document.getElementById('convert-choice');
            const button = document.querySelector('.convert-btn');
            if (!choice) return;
            if (button) button.style.display = 'none';
            choice.style.display = '';
            const first = choice.querySelector('.inline-choice-btn');
            if (first) first.focus();
        },

        hideChoice() {
            const choice = document.getElementById('convert-choice');
            if (choice) choice.style.display = 'none';
            const button = document.querySelector('.convert-btn');
            if (button) {
                button.style.display = '';
                button.focus();
            }
        },

        /**
         * @param {'file'|'folder'} scope
         */
        async run(scope) {
            this.hideChoice();
            if (!State.currentFile || running) return;
            statusFolder = State.currentFile.substring(0, State.currentFile.lastIndexOf('/'));

            const button = document.querySelector('.convert-btn');
            const fileAtStart = State.currentFile;
            const folderAtStart = State.currentPath;

            running = true;
            if (button) {
                button.disabled = true;
                ButtonStatus.showButtonStatus(button, 'Working...', 'processing', 0);
            }
            setStatus('Starting...', '');

            try {
                const start = await request('/convert', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: State.currentFile, scope })
                });

                if (start.status === 'nothing') {
                    setStatus(start.message, 'success');
                    if (button) ButtonStatus.showButtonStatus(button, 'Nothing to do', 'success', 3000);
                    return;
                }

                let job = null;
                while (true) {
                    await sleep(POLL_INTERVAL);
                    job = await request(`/convert/${start.jobId}`);
                    if (job.status !== 'running') break;
                    if (job.stage === 'converting') {
                        setStatus(`Converting ${Math.min(job.progress + 1, job.total)}/${job.total}...`, '');
                    } else if (job.stage === 'analysing') {
                        setStatus(`ReplayGain: analysing ${job.progress}/${job.total}...`, '');
                    } else if (job.stage === 'writing') {
                        setStatus(`ReplayGain: writing tags ${job.progress}/${job.total}...`, '');
                    }
                }

                const result = job.result || {};
                const errors = result.errors || [];
                if (errors.length) console.error('Convert errors:', errors);

                if (job.status === 'done') {
                    const n = result.converted || 0;
                    let text = `Converted ${n} file${n === 1 ? '' : 's'} to 16/44.1`;
                    if (start.skipped) text += ` (${start.skipped} already 16-bit, left alone)`;
                    if (result.originalsFolder) text += ` · originals in ${result.originalsFolder}`;
                    if (result.albumGain) text += ` · ReplayGain updated`;
                    if (errors.length) text += ` · ${errors.length} error${errors.length === 1 ? '' : 's'}: ${errors[0]}`;
                    setStatus(text, errors.length ? 'warning' : 'success');
                    if (button) ButtonStatus.showButtonStatus(button, 'Done!', errors.length ? 'warning' : 'success', 3000);
                } else {
                    let text = job.message || 'Conversion failed';
                    if (errors.length) text += `: ${errors[0]}`;
                    setStatus(text, 'error');
                    if (button) ButtonStatus.showButtonStatus(button, 'Failed', 'error', 3000);
                }

                // Refresh: file sizes / formats changed, and the originals folder appeared
                const ns = window.MetadataRemote;
                if (ns.History && ns.History.Manager && ns.History.Manager.loadHistory) {
                    ns.History.Manager.loadHistory();
                }
                // Show the new "<album>_originals" folder next to the album folder
                if (result.originalsFolder && folderAtStart && ns.Navigation && ns.Navigation.Tree) {
                    try {
                        const parent = folderAtStart.includes('/') ? folderAtStart.substring(0, folderAtStart.lastIndexOf('/')) : '';
                        const data = parent ? await ns.API.loadTreeChildren(parent) : await ns.API.loadTree();
                        State.treeData[parent] = data.items;
                        ns.Navigation.Tree.rebuildTree();
                    } catch (e) { /* tree refresh is optional */ }
                }
                if (ns.Files && ns.Files.Manager && State.currentPath === folderAtStart) {
                    await ns.Files.Manager.loadFiles(folderAtStart);
                    const li = Array.from(document.querySelectorAll('#file-list li[data-filepath]'))
                        .find(node => node.dataset.filepath === fileAtStart);
                    if (li) {
                        li.classList.add('selected');
                        State.selectedListItem = li;
                        await ns.Files.Manager.loadFile(fileAtStart, li);
                    }
                }
            } catch (err) {
                console.error('Convert error:', err);
                setStatus(err.message || 'Conversion failed', 'error');
                if (button) ButtonStatus.showButtonStatus(button, 'Failed', 'error', 3000);
            } finally {
                running = false;
                if (button) button.disabled = false;
            }
        }
    };
})();
