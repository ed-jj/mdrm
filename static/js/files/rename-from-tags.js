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
 * "Rename files": renames every music file in the current folder to
 * [disc.]NN. Artist - Title (title max 30 characters), after a preview popup.
 * Undoable from the history panel.
 */

(function() {
    window.MetadataRemote = window.MetadataRemote || {};
    window.MetadataRemote.Files = window.MetadataRemote.Files || {};

    const State = window.MetadataRemote.State;

    async function post(url, body) {
        const res = await fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok && !data.status) throw new Error(data.error || `Request failed (${res.status})`);
        return data;
    }

    // Status text belongs to the folder it was about: it is hidden when you move to another folder
    let statusFolder = null;
    function setStatus(text, type) {
        window.MetadataRemote.UI.Utilities.setFolderStatus(text, type, statusFolder);
    }

    function folderOfCurrent() {
        if (State.currentFile) return State.currentFile.substring(0, State.currentFile.lastIndexOf('/'));
        return State.currentPath || '';
    }

    let folder = null;
    let busy = false;

    window.MetadataRemote.Files.RenameFromTags = {
        async open() {
            if (busy) return;
            folder = folderOfCurrent();
            statusFolder = folder;
            const box = document.getElementById('rename-box');
            const tbody = document.getElementById('rename-tbody');
            const summary = document.getElementById('rename-summary');
            const confirmBtn = document.getElementById('rename-confirm');
            tbody.innerHTML = '<tr><td colspan="2" class="rename-loading">Reading tags...</td></tr>';
            summary.textContent = '';
            confirmBtn.disabled = true;
            document.getElementById('rename-subtitle').textContent =
                `${folder.split('/').pop() || 'Music'} · [disc.]track. Artist - Title`;
            document.getElementById('rename-overlay').classList.add('active');
            box.classList.add('active');

            try {
                const data = await post('/rename-from-tags/preview', { folderPath: folder });
                if (data.error) throw new Error(data.error);
                tbody.innerHTML = '';
                let renames = 0, same = 0, problems = 0;
                data.files.forEach(f => {
                    const tr = document.createElement('tr');
                    tr.className = `rename-row ${f.status}`;
                    const oldTd = document.createElement('td');
                    oldTd.textContent = f.old;
                    const newTd = document.createElement('td');
                    if (f.status === 'same') {
                        newTd.textContent = 'unchanged';
                        same++;
                    } else if (f.status === 'rename') {
                        newTd.textContent = f.new;
                        renames++;
                    } else {
                        newTd.textContent = f.new;
                        const note = document.createElement('div');
                        note.className = 'rename-note';
                        note.textContent = `Skipped: ${f.error || 'error'}`;
                        newTd.appendChild(note);
                        problems++;
                    }
                    tr.appendChild(oldTd);
                    tr.appendChild(newTd);
                    tbody.appendChild(tr);
                });
                if (!data.files.length) {
                    tbody.innerHTML = '<tr><td colspan="2" class="rename-loading">No music files in this folder</td></tr>';
                }
                const parts = [`${renames} to rename`];
                if (same) parts.push(`${same} already named correctly`);
                if (problems) parts.push(`${problems} skipped`);
                summary.textContent = parts.join(' · ');
                confirmBtn.disabled = renames === 0;
                confirmBtn.textContent = renames ? `Rename ${renames} file${renames === 1 ? '' : 's'}` : 'Rename';
                (renames ? confirmBtn : box.querySelector('.unsaved-cancel')).focus();
            } catch (err) {
                tbody.innerHTML = '';
                summary.textContent = err.message || 'Could not read the folder';
                summary.classList.add('error');
            }
        },

        close() {
            document.getElementById('rename-overlay').classList.remove('active');
            document.getElementById('rename-box').classList.remove('active');
            document.getElementById('rename-summary').classList.remove('error');
        },

        async apply() {
            if (busy || folder === null) return;
            busy = true;
            const confirmBtn = document.getElementById('rename-confirm');
            confirmBtn.disabled = true;
            confirmBtn.textContent = 'Renaming...';
            const fileBefore = State.currentFile;
            try {
                const data = await post('/rename-from-tags', { folderPath: folder });
                this.close();
                const errors = data.errors || [];
                if (errors.length) console.error('Rename errors:', errors);
                let text = `Renamed ${data.renamed} file${data.renamed === 1 ? '' : 's'}`;
                if (errors.length) text += ` · ${errors.length} skipped: ${errors[0]}`;
                setStatus(text, errors.length ? 'warning' : 'success');

                const ns = window.MetadataRemote;
                if (ns.History && ns.History.Manager && ns.History.Manager.loadHistory) ns.History.Manager.loadHistory();
                if (ns.Files.Manager && State.currentPath === folder) {
                    await ns.Files.Manager.loadFiles(folder);
                    const current = fileBefore && data.pathMap && data.pathMap[fileBefore] ? data.pathMap[fileBefore] : fileBefore;
                    const li = current && ns.Files.Manager.findListItem(current);
                    if (li) await ns.Files.Manager.loadFile(current, li);
                    setStatus(text, errors.length ? 'warning' : 'success');
                }
            } catch (err) {
                this.close();
                setStatus(err.message || 'Rename failed', 'error');
            } finally {
                busy = false;
            }
        }
    };

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && document.getElementById('rename-box')?.classList.contains('active')) {
            e.preventDefault();
            window.MetadataRemote.Files.RenameFromTags.close();
        }
    });
})();
