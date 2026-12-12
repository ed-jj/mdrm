# <img src="screenshots/mdrm-icon-for-light-bg.svg" alt="Alt Text" width="25" height="21"> Metadata Remote (mdrm) v1.2.0

Web-based audio metadata editor for headless servers.

Edit audio file metadata through a browser interface, designed for servers without desktop environments.

![Screenshot](screenshots/main-interface.png)

## Why?

Need to edit audio metadata on a headless server? Until now you had to either use complex CLI tools over SSH, download files to edit locally, or navigate heavyweight library managers like Beets that require database backends, import pipelines, and complex configuration. Metadata Remote _"just does one thing well"_ — spin up a Docker container, open a browser on any device, and edit your metadata. That's it.

## Quick Start

```bash
# Download docker-compose.yml
wget https://raw.githubusercontent.com/wow-signal-dev/metadata-remote/main/docker-compose.yml

# Edit your music directory path
nano docker-compose.yml  # Change /path/to/your/music:/music

# Start the service
docker compose up -d    # For Docker Compose V2 (newer installations)
# OR
docker-compose up -d    # For Docker Compose V1 (legacy installations)

# Access the web interface
open http://localhost:8338
```

Multi-architecture Docker images available for x86_64, ARM64, and ARMv7.

## Fork additions (ed-jj/mdrm)

- **Extra permanent tag fields** in the top section of the metadata panel: `RATING`, `TRACKTOTAL`, `DISCTOTAL`, `ORIGINALYEAR`, `DISCSUBTITLE`, `LABEL`, `CUSTOM2`, `GROUPING`, `RELEASETYPE`, `CUSTOM1` and `COUNTRY`. They are written exactly like fields created with "Add new metadata field" (e.g. Vorbis comments of the same name in FLAC/OGG; `TXXX` frames in MP3, except `LABEL` → `TPUB` and `GROUPING` → `GRP1`, the grouping frame used by iTunes and read by Navidrome), and each one can be applied to the current file or to every file in the current folder.
- **Delete art** asks whether to remove the embedded artwork from this file or from every file in the current folder (not subfolders). Undoable from the history panel.
- **RG** (ReplayGain) measures loudness with ffmpeg (EBU R128 / ITU-R BS.1770, ReplayGain 2.0 reference of -18 LUFS, sample peak) and writes `REPLAYGAIN_TRACK_GAIN`, `REPLAYGAIN_TRACK_PEAK`, `REPLAYGAIN_ALBUM_GAIN` and `REPLAYGAIN_ALBUM_PEAK` to every file in the current folder, treating the folder as one album. Album gain is computed from all tracks' audio together (as foobar2000 does), not as an average of track gains. Requires `ffmpeg`, which the Docker image includes.
- **DR** measures the Dynamic Range of every file in the current folder (treated as one album) the way foobar2000's foo_dynamic_range does (3-second blocks, loudest 20% RMS vs second-highest peak), writes `DYNAMIC RANGE` and `ALBUM DYNAMIC RANGE` tags and saves a `foo_dr.txt` log in the folder in foo_dynamic_range's layout. Verified against foobar2000's log for a real track (DR, peak and RMS columns identical).
- **Spectro** (spectrogram) button opens the selected file's spectrogram in a new tab, rendered by ffmpeg (`showspectrumpic`) at exactly the size of the screen it's viewed on (phone, tablet or desktop, re-rendered on rotation/resize), with frequency, time and dB axes drawn by the page; linear/log frequency, combined/separate channels, and a PNG download with ffmpeg's own axes. Images are cached until the file changes. The button only appears when the server's ffmpeg supports it.
- **Convert 16/44.1** (FLAC only, this file or whole folder) converts to 16-bit / 44.1 kHz FLAC with ffmpeg (SoX resampler when available, triangular dither, and a small gain reduction only if resampling would clip). Files that are already 16/44.1 or 16/48 are left alone. Tags and artwork are copied, the result is verified, and the originals are moved to a folder named `<album>_originals` next to the album folder (e.g. `music/new/Album_originals/track.flac`). ReplayGain is then recalculated for the folder.
- **Delete selected tags**: tick boxes next to the Extended metadata fields (the box on the section header ticks them all), then delete the ticked tags from this file or the whole folder.
- **Audio properties**: the four ReplayGain tags and the two Dynamic Range tags are shown in their own collapsible section under Extended metadata fields.
- **File details**: a line under the file name shows bit depth / sample rate / format / size, and the Files header shows the number of files and their total size.
- **Material You theme** (blue) in light and dark, following the system setting automatically; the toggle in the header overrides it (flip it back to match the system to return to automatic). New toolbox app icon / favicon.
- **Back button**: the phone / browser back button steps back through panels and previously tapped folders instead of leaving the page.
- **Rename files** renames every music file in the folder to `[disc.]NN. Artist - Title` from its tags, after a preview popup listing old → new names. The disc number is included only when the total discs tag has a value (even if it's 1); the track number gets a leading zero and is left out if missing; the track artist is used ("Unknown Artist" if missing); the title is cut to 30 characters ("Unknown Title" if missing); characters Windows doesn't allow (`? : / \ * " < > |`) become `_`. Undoable from the history panel.
- **Images in album folders**: `.jpg` / `.png` files are listed in the Files panel. Selecting one shows its dimensions and size, a preview, and a button to rename it to `folder.jpg` / `folder.png`. The upload button in the Files header adds an image to the current folder (a file with the same name is replaced).
- The app is called **tag.toolbox** (header, browser tab, home-screen name).
- **Tags with several values** (e.g. two GENRE entries, an MP3 with two artists) show all their values joined with `; `, as foobar2000 does. When saving, Genre is always split back into separate values at `;` (so typing `Grime; Pop` writes two genres), and so is any tag that already has several values in the file; other tags are written exactly as typed.
- **Long values shown in full**: tag boxes wrap and grow to fit their text (no more "Click to view/edit" popup). Enter finishes editing; Shift+Enter adds a line break (e.g. lyrics).
- **‹ › keep your place**: stepping to the previous / next file keeps the tag panel scrolled to the same tag, so you can check one tag across files. On desktop the file name and ‹ › stay pinned at the top of the panel.
- **Mini player**: while a file is playing (or paused) a small player at the bottom of the screen shows play/pause, a seek bar and the file name, on every panel. Playback keeps going while you browse folders and edit tags.
- **Previous / next file buttons** (‹ ›) next to the filename step through the files of the selected folder in the order shown in the Files list. If there are unsaved edits you're asked whether to save them first.
- **Mobile layout**: on screens up to 900px wide (phones, portrait tablets) the three columns become one panel at a time, switched with a bottom tab bar (folders / files / tags). Tapping a folder with audio files opens Files, tapping a file opens Tags, and the ‹ › buttons sit at the ends of the tab bar while editing tags.

## Key Features

### Complete Metadata Control
- **Full field access** - View and edit ALL text metadata fields, organized into Standard and Extended categories
- **Field management** - Create new custom fields or delete existing ones, with full undo/redo support
- **Bulk operations** - Apply any changes to individual files or entire folders with one click
- **Long-form editor** - Automatically-appearing dedicated editor for lyrics and metadata content over 100 characters

### Intelligent Metadata Suggestions
- **Smart inference** - Analyzes filenames, folder patterns, and sibling files to suggest metadata
- **MusicBrainz integration** - Combines local context with online database queries
- **Confidence scoring** - Presents suggestions ranked by confidence percentage
- **Edge case handling** - Specialized strategies for classical music, compilations, and live recordings

### Powerful File Management
- **In-browser playback** - Stream files directly in the UI
- **Direct editing** - Rename files and folders without leaving the interface
- **Format support** - MP3, FLAC, OGG, OPUS, M4A, M4B, WMA, WAV, and WavPack
- **Album art control** - Upload, preview, delete, and bulk apply artwork with automatic corruption repair
- **Editing history** - Full undo/redo for up to 1000 operations, including bulk changes

### Keyboard-First Design
- **Complete keyboard control** - Every feature accessible without a mouse
- **Efficient navigation** - Arrow keys, Tab switching, Enter to play/edit, Escape to save
- **Smart shortcuts** - Double-tap Enter to rename folders, single Enter to edit fields

### Modern, Lightweight Architecture
- **Compact** - Just 81.6 MB container size using optimized Mutagen library
- **Production-ready** - Gunicorn server with reverse proxy support
- **Theme switching** - Toggle between light and dark modes
- **Multi-platform** - Native support for x86_64, ARM64, and ARMv7

### Additional Capabilities
Real-time search filtering • Resizable workspace panels • History tracking through renames • Extended metadata viewer • Automatic image repair • No external dependencies • Clean visual feedback • Responsive design

## Comparison with Other Tools

| | Metadata Remote | Mp3tag | MusicBrainz Picard | Beets |
|---------|----------------|--------|-------------------|-------|
| **Works on headless servers** | ✅ Yes | ❌ No | ❌ No | ✅ Yes |
| **Setup time** | ✅ < 1 minute | — | — | ❌ 30+ minutes |
| **Edit without importing** | ✅ Direct file editing | — | — | ❌ Must import to library |
| **Visual interface** | ✅ Full web UI | — | — | ⚠️ Terminal or basic web |
| **Bulk operations** | ✅ Click and edit | — | — | ⚠️ Command-line only |
| **Undo/safety** | ✅ Full history | — | — | ❌ No undo |
| **Learning curve** | ✅ None | — | — | ❌ Steep |
| **Smart suggestions** | ✅ Multi-source inference | — | — | ⚠️ MusicBrainz only |

## Usage Guide

### Navigation

**Essential Controls**
- **↑↓** Navigate files/folders
- **PgUp/PgDn** Jump by pages
- **Tab** Switch between panes
- **Enter** Expand folders / Play files / Edit fields
- **Esc** Cancel edits / Close dialogs
- **Double Enter** Rename folders
- **Shift+Delete** Delete metadata fields
- **Alt+T** Toggle theme
- **?** Show help

**Editing Workflow**
1. Navigate to any metadata field and press Enter to edit
2. Make your changes, then Enter to save or Esc to cancel
3. Navigate to "File" or "Folder" buttons to save changes to one file or all files in the folder

All functionality is keyboard accessible - mouse optional. See the in-app help guide (?) for complete keyboard shortcuts.

### Smart Metadata Inference
When you click on an empty metadata field, Metadata Remote will:
1. Analyze the filename, folder structure, and nearby files
2. Query MusicBrainz if needed for additional data
3. Present suggestions with synthesized confidence scores
4. Just click any suggestion to apply it instantly

### Editing History
- **Bottom panel**: Click to expand the editing history view
- **Timeline view**: See all changes in chronological order
- **Undo/Redo**: Revert or reapply any change in any order (up to 1000 changes)
- **Filename tracking**: Undo/redo works even after renaming files - filename changes don't break metadata edit history
- **Batch tracking**: Even bulk operations can be undone
- **Clear history**: Remove all history when needed

### Bulk Operations
- **Apply to File**: Save a single field to the current file
- **Save all fields to file**: Save all metadata fields to a single file at once
- **Apply to Folder**: Apply any field value to all files in the folder
- **Album Art**: Upload once, apply to entire album folders
- **Smart workflow**: Navigate → Edit → Apply to folder

### Album Art Management
- **Upload**: Click "Upload Image" to add new art
- **Save Image**: Save only the album art without other metadata
- **Apply to Folder**: Apply the same art to all files in the folder
- **Delete**: Remove embedded album art
- **Auto-repair**: Corrupted art is automatically detected and fixed

## Installation

### Docker Compose (Recommended)

```yaml
version: '3.8'
services:
  metadata-remote:
    image: ghcr.io/wow-signal-dev/metadata-remote:latest
    container_name: metadata-remote
    ports:
      - "8338:8338"
    volumes:
      - /your/music/directory:/music
      # To add multiple music folders, mount them as well like this:
      # - /path/to/music1:/music/Library1
      # - /path/to/music2:/music/Library2
      # ... etc.
    environment:
      - PUID=1000
      - PGID=1000
    restart: unless-stopped
```

### Running the Container

```bash
# For newer Docker installations (Compose V2):
docker compose up -d

# For older installations (Compose V1):
docker-compose up -d
```

### Docker Run

```bash
docker run -d \
  --name metadata-remote \
  -p 8338:8338 \
  -v /your/music:/music \
  -e PUID=1000 \
  -e PGID=1000 \
  ghcr.io/wow-signal-dev/metadata-remote:latest
```

## Use Cases

### Headless Media Servers
- **Jellyfin/Plex preparation**: Organize metadata before library imports
- **NAS systems**: TrueNAS, Unraid, Synology - edit without desktop apps
- **VPS music libraries**: Cloud servers with no GUI access  
- **Raspberry Pi setups**: Lightweight enough for minimal hardware

### Large-Scale Operations
- **Bulk metadata cleanup**: Process thousands of files efficiently
- **Archive digitization**: Organize newly ripped collections
- **Mixed format libraries**: Handle different formats intelligently
- **Library maintenance**: Ongoing organization without workflow disruption

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `PUID` | 1000 | User ID for file permissions |
| `PGID` | 1000 | Group ID for file permissions |
| `MUSIC_DIR` | /music | Internal container music path |

### Port Configuration

- `8338` - Web interface (configurable in docker-compose.yml)

### Volume Mounts

- `/music` - Mount your music directory here (read/write access required)

## Architecture

### Backend
- **Framework**: Python Flask
- **Audio Processing**: For reading/writing metadata:
  - **Primary**: [Mutagen](https://mutagen.readthedocs.io/) library for direct metadata manipulation
  - **Fallback**: FFmpeg/FFprobe for formats not supported by Mutagen
- **Inference Engine**: Custom pattern recognition algorithm + MusicBrainz API
- **History System**: In-memory with temporary file storage for album art

### Frontend
- **Framework**: Vanilla JavaScript (no dependencies)
- **UI Components**: Custom-built with modern CSS
- **State Management**: Centralized state object pattern
- **Performance**: Debounced operations, request cancellation

### Container
- **Base**: Alpine Linux (ultra-lightweight)
- **Size**: Only 81.6MB
- **Architecture**: Multi-arch support (x86_64, ARM64, ARMv7)
- **Dependencies**: Self-contained, no external requirements

## Troubleshooting

### Permission Issues
Ensure PUID/PGID match your user:
```bash
id -u  # Your user ID
id -g  # Your group ID
```

### Can't Access the Interface
```bash
docker ps               # Check if container is running
docker compose logs     # View logs for errors
docker-compose logs     # View logs for errors (for older Docker installations)
```

### Inference Not Working
- Ensure you have internet connectivity for MusicBrainz queries
- Check browser console for errors
- Try refreshing the page

### History Not Saving
- History is stored in memory and clears on container restart
- This is by design for privacy and performance
- Future versions may add persistent storage options

### Container Not Starting
```bash
# Check container logs
docker compose logs metadata-remote    # (or docker-compose logs for older installations)

# Verify volume mounts
docker inspect metadata-remote
```

### Network Access Issues
```bash
# Verify container is running
docker ps

# Check port binding
netstat -tulpn | grep 8338
```

## Security

**⚠️ Important**: This application is designed for internal network use. Do not expose directly to the internet without proper authentication and encryption (reverse proxy with SSL recommended).

## Contributing

Contributions welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

### Development Setup
```bash
git clone https://github.com/wow-signal-dev/metadata-remote.git
cd metadata-remote
# See CONTRIBUTING.md for local development setup
```

## Contributors

- [@gauravjot](https://github.com/gauravjot) - File filtering feature
- [@you](https://github.com/you) - Your contribution here!

## License

AGPL-3.0 License - see [LICENSE](LICENSE) file for details.

## Acknowledgments

- [Mutagen](https://github.com/quodlibet/mutagen) - Python multimedia tagging library (LGPL-2.1+)
- [MusicBrainz](https://musicbrainz.org) for their amazing open music database
- All our users and contributors

---

**Built with ❤️ for the self-hosted media server community**
