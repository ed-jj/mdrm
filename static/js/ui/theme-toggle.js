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
 * Theme Toggle Module
 * Follows the system light/dark setting automatically. The toggle in the header
 * is a manual override (remembered in localStorage); flipping it back to match
 * the system clears the override so the app follows the system again.
 */

(function() {
    'use strict';
    
    window.MetadataRemote = window.MetadataRemote || {};
    window.MetadataRemote.UI = window.MetadataRemote.UI || {};
    
    const ThemeToggle = {
        STORAGE_KEY: 'metadataRemote.theme',
        DARK_THEME: 'dark',
        LIGHT_THEME: 'light',
        
        currentTheme: null,
        checkboxElement: null,
        media: null,
        isInitialized: false,
        
        init() {
            if (this.isInitialized) return;
            this.isInitialized = true;
            
            this.checkboxElement = document.getElementById('theme-switch');
            this.media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;
            this.currentTheme = this.getOverride() || this.systemTheme();
            
            this.setupEventListeners();
            this.applyTheme();
        },
        
        systemTheme() {
            return this.media && this.media.matches ? this.LIGHT_THEME : this.DARK_THEME;
        },
        
        getOverride() {
            try {
                const v = localStorage.getItem(this.STORAGE_KEY);
                return v === this.LIGHT_THEME || v === this.DARK_THEME ? v : null;
            } catch (e) {
                return null;
            }
        },
        
        setOverride(theme) {
            try {
                if (theme === null) localStorage.removeItem(this.STORAGE_KEY);
                else localStorage.setItem(this.STORAGE_KEY, theme);
            } catch (e) { /* storage unavailable: theme just won't be remembered */ }
        },
        
        applyTheme() {
            const root = document.documentElement;
            const light = this.currentTheme === this.LIGHT_THEME;
            if (light) root.setAttribute('data-theme', 'light');
            else root.removeAttribute('data-theme');
            
            if (this.checkboxElement) {
                this.checkboxElement.checked = light;
                this.checkboxElement.setAttribute('aria-checked', light ? 'true' : 'false');
            }
            const meta = document.querySelector('meta[name="theme-color"]');
            if (meta) meta.setAttribute('content', light ? '#F9F9FF' : '#111318');
            
            if (window.MetadataRemote.State) {
                window.MetadataRemote.State.currentTheme = this.currentTheme;
            }
        },
        
        toggleTheme() {
            this.currentTheme = this.currentTheme === this.DARK_THEME ? this.LIGHT_THEME : this.DARK_THEME;
            // Matching the system again = back to automatic
            this.setOverride(this.currentTheme === this.systemTheme() ? null : this.currentTheme);
            this.applyTheme();
            document.dispatchEvent(new CustomEvent('themeChanged', { detail: { theme: this.currentTheme } }));
        },
        
        setupEventListeners() {
            if (this.checkboxElement) {
                this.checkboxElement.addEventListener('change', () => this.toggleTheme());
            }
            
            // Keyboard shortcut (Alt+T / Option+T on Mac)
            document.addEventListener('keydown', (e) => {
                const isAltT = (e.altKey || e.metaKey) && e.key.toLowerCase() === 't' && !e.ctrlKey && !e.shiftKey;
                if (isAltT) {
                    e.preventDefault();
                    this.toggleTheme();
                }
            });
            
            // System switched light/dark: follow it unless the user overrode it
            if (this.media) {
                const onChange = () => {
                    if (!this.getOverride()) {
                        this.currentTheme = this.systemTheme();
                        this.applyTheme();
                    }
                };
                if (this.media.addEventListener) this.media.addEventListener('change', onChange);
                else if (this.media.addListener) this.media.addListener(onChange);
            }
            
            // Override changed in another tab
            window.addEventListener('storage', (e) => {
                if (e.key === this.STORAGE_KEY) {
                    this.currentTheme = this.getOverride() || this.systemTheme();
                    this.applyTheme();
                }
            });
        }
    };
    
    window.MetadataRemote.UI.ThemeToggle = ThemeToggle;
})();
