"use strict";

// 크리스마스 플레이어의 재생 및 화면 제어
class ChristmasPlayer {
    constructor() {
        this.playlist = [];
        this.currentIndex = -1;
        this.isPlaying = false;
        this.isShuffle = false;
        this.repeatMode = 0;
        this.isCrossfadeEnabled = false;
        this.crossfadeDuration = 5;
        this.volume = 0.8;

        this.audioElements = [new Audio(), new Audio()];
        this.audioElements.forEach(audio => audio.preload = "auto");
        this.activeAudioIndex = 0;
        this.audioContext = null;
        this.gainNodes = [];
        this.crossfadeTimer = null;
        this.isCrossfading = false;
        this.crossfadeStarted = false;
        this.isSeeking = false;
        this.favoriteTracks = new Set();
        this.filteredTracks = [];
        this.elements = {};

        this.initializeElements();
        this.initializeEvents();
        this.initializeAudio();
        this.initializeSnow();
        this.initializeDate();
        this.updateVolumeDisplay();
        this.loadLibrary();
    }

    initializeElements() {
        const ids = [
            "reloadLibraryButton", "playButton", "previousButton", "nextButton",
            "shuffleButton", "repeatButton", "progressBar", "currentTime",
            "duration", "volumeBar", "volumeValue", "trackTitle", "trackArtist",
            "playlistList", "playlistCount", "totalDuration", "searchInput",
            "sortButton", "favoriteButton", "crossfadeToggle", "crossfadeDuration",
            "crossfadeValue", "currentDate", "snowContainer"
        ];
        ids.forEach(id => this.elements[id] = document.getElementById(id));
    }

    initializeEvents() {
        const el = this.elements;
        el.reloadLibraryButton.addEventListener("click", () => this.loadLibrary(true));
        el.playButton.addEventListener("click", () => this.togglePlayback());
        el.previousButton.addEventListener("click", () => this.previousTrack());
        el.nextButton.addEventListener("click", () => this.nextTrack());
        el.shuffleButton.addEventListener("click", () => this.toggleShuffle());
        el.repeatButton.addEventListener("click", () => this.toggleRepeat());

        el.progressBar.addEventListener("input", () => {
            this.isSeeking = true;
            const time = this.getActiveAudio().duration * Number(el.progressBar.value) / 100;
            if (Number.isFinite(time)) el.currentTime.textContent = this.formatTime(time);
        });
        el.progressBar.addEventListener("change", () => {
            const audio = this.getActiveAudio();
            if (Number.isFinite(audio.duration)) {
                audio.currentTime = audio.duration * Number(el.progressBar.value) / 100;
            }
            this.isSeeking = false;
        });
        el.volumeBar.addEventListener("input", () => this.setVolume(Number(el.volumeBar.value)));
        el.searchInput.addEventListener("input", () => this.renderPlaylist());
        el.sortButton.addEventListener("click", () => this.sortPlaylist());
        el.favoriteButton.addEventListener("click", () => this.toggleFavorite());

        el.crossfadeToggle.addEventListener("change", event => {
            this.isCrossfadeEnabled = event.target.checked;
            this.resetCrossfade();
        });
        el.crossfadeDuration.addEventListener("input", event => {
            this.crossfadeDuration = Number(event.target.value);
            el.crossfadeValue.textContent = this.crossfadeDuration;
        });
    }

    initializeAudio() {
        this.audioElements.forEach((audio, index) => {
            audio.addEventListener("timeupdate", () => {
                if (index === this.activeAudioIndex) {
                    this.updateProgress();
                    this.checkCrossfade();
                }
            });
            audio.addEventListener("loadedmetadata", () => {
                if (index === this.activeAudioIndex) {
                    this.updateDuration();
                    this.updatePlaylistInformation();
                }
            });
            audio.addEventListener("ended", () => {
                if (index === this.activeAudioIndex) this.handleTrackEnded();
            });
            audio.addEventListener("error", () => {
                if (index === this.activeAudioIndex && audio.src) {
                    this.showMessage("음원 파일을 불러오지 못했습니다. 음원 경로를 확인해 주세요.");
                }
            });
        });
    }

    async loadLibrary(showResult = false) {
        this.elements.playlistCount.textContent = "LOADING LIBRARY...";
        try {
            const tracks = await window.audioProvider.loadPlaylist();
            const oldId = this.playlist[this.currentIndex]?.id ?? null;

            this.pause();
            this.finishCrossfade();
            this.playlist = tracks;
            this.currentIndex = oldId
                ? this.playlist.findIndex(track => track.id === oldId)
                : -1;
            if (this.currentIndex < 0 && this.playlist.length) this.currentIndex = 0;

            if (this.playlist.length) await this.selectTrack(this.currentIndex, false);
            else this.clearCurrentTrack();

            this.renderPlaylist();
            this.updatePlaylistInformation();
            if (showResult) this.showMessage(`${this.playlist.length}곡을 라이브러리에서 불러왔습니다.`);
        } catch (error) {
            console.error("음원 라이브러리 로딩 오류:", error);
            this.playlist = [];
            this.currentIndex = -1;
            this.clearCurrentTrack();
            this.renderPlaylist();
            this.elements.playlistCount.textContent = "LIBRARY ERROR";
            this.showMessage(error.message || "음원 라이브러리를 불러오지 못했습니다.");
        }
    }

    clearCurrentTrack() {
        this.audioElements.forEach(audio => {
            audio.pause();
            audio.removeAttribute("src");
            audio.load();
        });
        this.currentIndex = -1;
        this.isPlaying = false;
        this.activeAudioIndex = 0;
        this.elements.trackTitle.textContent = "Christmas is waiting";
        this.elements.trackArtist.textContent = "Your music library is empty";
        this.elements.favoriteButton.textContent = "♡";
        this.elements.favoriteButton.classList.remove("active");
        this.resetProgress();
        this.updatePlayButton();
    }

    async initializeAudioContext() {
        if (this.audioContext) {
            if (this.audioContext.state === "suspended") await this.audioContext.resume();
            return;
        }
        const Context = window.AudioContext || window.webkitAudioContext;
        if (!Context) throw new Error("Web Audio API를 지원하지 않는 브라우저입니다.");

        this.audioContext = new Context();
        this.audioElements.forEach((audio, index) => {
            const source = this.audioContext.createMediaElementSource(audio);
            const gain = this.audioContext.createGain();
            source.connect(gain);
            gain.connect(this.audioContext.destination);
            this.gainNodes[index] = gain;
            gain.gain.value = index === this.activeAudioIndex ? this.volume : 0;
        });
        if (this.audioContext.state === "suspended") await this.audioContext.resume();
    }

    getActiveAudio() { return this.audioElements[this.activeAudioIndex]; }
    getInactiveAudioIndex() { return this.activeAudioIndex === 0 ? 1 : 0; }

    async selectTrack(index, autoplay = true) {
        if (index < 0 || index >= this.playlist.length) return;
        this.clearCrossfadeTimer();
        if (this.isCrossfading) this.finishCrossfade();
        this.audioElements.forEach(audio => audio.pause());

        const previousIndex = this.currentIndex;
        this.currentIndex = index;
        this.activeAudioIndex = 0;
        const track = this.playlist[index];
        const audio = this.getActiveAudio();
        audio.src = track.audioUrl;
        audio.currentTime = 0;
        audio.volume = this.volume;
        audio.load();

        if (this.gainNodes.length) {
            const now = this.audioContext.currentTime;
            this.gainNodes.forEach((node, i) => {
                node.gain.cancelScheduledValues(now);
                node.gain.setValueAtTime(i === 0 ? this.volume : 0, now);
            });
        }
        this.updateTrackInformation();
        this.renderPlaylist();
        this.resetProgress();
        if (autoplay) await this.play();
        else {
            this.isPlaying = false;
            this.updatePlayButton();
        }
        if (previousIndex !== index) this.updateFavoriteButton();
    }

    async play() {
        if (!this.playlist.length || this.currentIndex < 0) {
            this.showMessage("재생할 음원이 라이브러리에 없습니다.");
            return;
        }
        try {
            await this.initializeAudioContext();
            await this.getActiveAudio().play();
            this.isPlaying = true;
            this.updatePlayButton();
        } catch (error) {
            console.error("재생 오류:", error);
            this.showMessage("재생할 수 없습니다. 음원 주소와 브라우저 접근 권한을 확인해 주세요.");
        }
    }

    pause() {
        this.getActiveAudio().pause();
        if (this.isCrossfading) this.audioElements[this.getInactiveAudioIndex()].pause();
        this.isPlaying = false;
        this.updatePlayButton();
    }

    async togglePlayback() {
        if (this.isPlaying) this.pause();
        else await this.play();
    }

    async previousTrack() {
        if (!this.playlist.length) return;
        if (this.getActiveAudio().currentTime > 3) {
            this.getActiveAudio().currentTime = 0;
            return;
        }
        await this.selectTrack((this.currentIndex - 1 + this.playlist.length) % this.playlist.length, true);
    }

    async nextTrack() {
        if (!this.playlist.length) return;
        if (this.repeatMode === 2 && this.playlist.length === 1) {
            await this.selectTrack(0, true);
            return;
        }
        const index = this.getNextTrackIndex();
        if (index === -1) this.pause();
        else await this.selectTrack(index, true);
    }

    getNextTrackIndex() {
        if (!this.playlist.length) return -1;
        if (this.isShuffle && this.playlist.length > 1) {
            let index;
            do { index = Math.floor(Math.random() * this.playlist.length); }
            while (index === this.currentIndex);
            return index;
        }
        if (this.currentIndex + 1 < this.playlist.length) return this.currentIndex + 1;
        return this.repeatMode === 1 ? 0 : -1;
    }

    async handleTrackEnded() {
        if (this.isCrossfading) return;
        if (this.repeatMode === 2) {
            await this.selectTrack(this.currentIndex, true);
            return;
        }
        const index = this.getNextTrackIndex();
        if (index === -1) {
            this.pause();
            this.getActiveAudio().currentTime = 0;
            this.updateProgress();
        } else await this.selectTrack(index, true);
    }

    toggleShuffle() {
        this.isShuffle = !this.isShuffle;
        this.elements.shuffleButton.classList.toggle("active", this.isShuffle);
        this.showMessage(this.isShuffle ? "셔플 재생 활성화" : "셔플 재생 비활성화");
    }

    toggleRepeat() {
        this.repeatMode = (this.repeatMode + 1) % 3;
        const button = this.elements.repeatButton;
        button.classList.toggle("active", this.repeatMode !== 0);
        button.textContent = this.repeatMode === 2 ? "↻¹" : "↻";
        this.showMessage(["반복 재생 꺼짐", "전체 반복 재생", "한 곡 반복 재생"][this.repeatMode]);
    }

    setVolume(value) {
        this.volume = Math.max(0, Math.min(1, value));
        const now = this.audioContext ? this.audioContext.currentTime : 0;
        if (this.gainNodes.length) {
            this.gainNodes[this.activeAudioIndex].gain.setTargetAtTime(this.volume, now, 0.03);
        } else this.getActiveAudio().volume = this.volume;
        this.updateVolumeDisplay();
    }

    updateVolumeDisplay() {
        this.elements.volumeBar.value = this.volume;
        this.elements.volumeValue.textContent = `${Math.round(this.volume * 100)}%`;
    }

    checkCrossfade() {
        if (!this.isCrossfadeEnabled || !this.isPlaying || this.isCrossfading ||
            this.crossfadeStarted || this.repeatMode === 2) return;
        const audio = this.getActiveAudio();
        const remaining = audio.duration - audio.currentTime;
        if (Number.isFinite(remaining) && remaining > 0 &&
            remaining <= this.crossfadeDuration) {
            const next = this.getNextTrackIndex();
            if (next !== -1) this.startCrossfade(next);
        }
    }

    async startCrossfade(nextIndex) {
        if (this.isCrossfading || this.crossfadeStarted) return;
        const current = this.getActiveAudio();
        const nextAudioIndex = this.getInactiveAudioIndex();
        const nextAudio = this.audioElements[nextAudioIndex];
        const nextTrack = this.playlist[nextIndex];
        if (!nextTrack || !Number.isFinite(current.duration)) return;

        try {
            await this.initializeAudioContext();
            if (!this.isPlaying || this.getActiveAudio() !== current) return;
            this.crossfadeStarted = true;
            this.isCrossfading = true;
            nextAudio.pause();
            nextAudio.src = nextTrack.audioUrl;
            nextAudio.currentTime = 0;

            await new Promise((resolve, reject) => {
                if (nextAudio.readyState >= 1) return resolve();
                const ready = () => { cleanup(); resolve(); };
                const failed = () => { cleanup(); reject(new Error("다음 음원을 불러오지 못했습니다.")); };
                const cleanup = () => {
                    nextAudio.removeEventListener("loadedmetadata", ready);
                    nextAudio.removeEventListener("error", failed);
                };
                nextAudio.addEventListener("loadedmetadata", ready, { once: true });
                nextAudio.addEventListener("error", failed, { once: true });
                nextAudio.load();
            });

            if (!this.isPlaying || this.getActiveAudio() !== current) {
                this.isCrossfading = false;
                this.crossfadeStarted = false;
                return;
            }
            await nextAudio.play();

            const now = this.audioContext.currentTime;
            const duration = this.crossfadeDuration;
            const currentGain = this.gainNodes[this.activeAudioIndex].gain;
            const nextGain = this.gainNodes[nextAudioIndex].gain;
            currentGain.cancelScheduledValues(now);
            nextGain.cancelScheduledValues(now);
            currentGain.setValueAtTime(this.volume, now);
            nextGain.setValueAtTime(0, now);
            currentGain.linearRampToValueAtTime(0, now + duration);
            nextGain.linearRampToValueAtTime(this.volume, now + duration);
            this.crossfadeTimer = setTimeout(
                () => this.completeCrossfade(nextIndex, nextAudioIndex),
                duration * 1000
            );
        } catch (error) {
            console.error("크로스페이드 오류:", error);
            this.isCrossfading = false;
            this.crossfadeStarted = false;
            nextAudio.pause();
            this.showMessage("크로스페이드에 실패했습니다.");
        }
    }

    completeCrossfade(nextIndex, nextAudioIndex) {
        const previous = this.activeAudioIndex;
        this.audioElements[previous].pause();
        this.audioElements[previous].currentTime = 0;
        this.activeAudioIndex = nextAudioIndex;
        this.currentIndex = nextIndex;
        this.isCrossfading = false;
        this.crossfadeStarted = false;
        this.crossfadeTimer = null;

        const now = this.audioContext.currentTime;
        this.gainNodes.forEach((node, i) => {
            node.gain.cancelScheduledValues(now);
            node.gain.setValueAtTime(i === nextAudioIndex ? this.volume : 0, now);
        });
        this.updateTrackInformation();
        this.renderPlaylist();
        this.updateProgress();
    }

    finishCrossfade() {
        this.clearCrossfadeTimer();
        if (this.gainNodes.length && this.audioContext) {
            const now = this.audioContext.currentTime;
            this.gainNodes.forEach((node, i) => {
                node.gain.cancelScheduledValues(now);
                node.gain.setValueAtTime(i === this.activeAudioIndex ? this.volume : 0, now);
            });
        }
        this.audioElements[this.getInactiveAudioIndex()].pause();
        this.isCrossfading = false;
        this.crossfadeStarted = false;
    }

    resetCrossfade() {
        if (!this.isCrossfadeEnabled && this.isCrossfading) this.finishCrossfade();
        this.crossfadeStarted = false;
        this.isCrossfading = false;
        this.clearCrossfadeTimer();
    }

    clearCrossfadeTimer() {
        if (this.crossfadeTimer !== null) {
            clearTimeout(this.crossfadeTimer);
            this.crossfadeTimer = null;
        }
    }

    updateTrackInformation() {
        const track = this.playlist[this.currentIndex];
        if (!track) return;
        this.elements.trackTitle.textContent = track.title;
        this.elements.trackArtist.textContent = track.artist;
        this.updateFavoriteButton();
        this.updateProgress();
        this.updateDuration();
    }

    updateFavoriteButton() {
        const track = this.playlist[this.currentIndex];
        if (!track) {
            this.elements.favoriteButton.textContent = "♡";
            this.elements.favoriteButton.classList.remove("active");
            return;
        }
        const favorite = this.favoriteTracks.has(track.id);
        this.elements.favoriteButton.textContent = favorite ? "♥" : "♡";
        this.elements.favoriteButton.classList.toggle("active", favorite);
    }

    toggleFavorite() {
        const track = this.playlist[this.currentIndex];
        if (!track) return;
        if (this.favoriteTracks.has(track.id)) this.favoriteTracks.delete(track.id);
        else this.favoriteTracks.add(track.id);
        this.updateFavoriteButton();
    }

    updateProgress() {
        if (this.isSeeking) return;
        const audio = this.getActiveAudio();
        if (!Number.isFinite(audio.duration) || audio.duration <= 0) {
            this.elements.progressBar.value = 0;
            this.elements.currentTime.textContent = "00:00";
            return;
        }
        this.elements.progressBar.value = audio.currentTime / audio.duration * 100;
        this.elements.currentTime.textContent = this.formatTime(audio.currentTime);
    }

    updateDuration() {
        const duration = this.getActiveAudio().duration;
        if (Number.isFinite(duration)) {
            this.elements.duration.textContent = this.formatTime(duration);
        }
    }

    resetProgress() {
        this.elements.progressBar.value = 0;
        this.elements.currentTime.textContent = "00:00";
        this.elements.duration.textContent = "00:00";
    }

    updatePlaylistInformation() {
        this.elements.playlistCount.textContent = `${this.playlist.length} TRACKS`;
        const total = this.playlist.reduce((sum, track) => sum + (track.duration || 0), 0);
        this.elements.totalDuration.textContent = `TOTAL ${this.formatTime(total)}`;
    }

    renderPlaylist() {
        const container = this.elements.playlistList;
        const keyword = this.elements.searchInput.value.trim().toLowerCase();
        this.filteredTracks = this.playlist
            .map((track, index) => ({ track, index }))
            .filter(({ track }) =>
                track.title.toLowerCase().includes(keyword) ||
                track.artist.toLowerCase().includes(keyword)
            );

        container.innerHTML = "";
        if (!this.filteredTracks.length) {
            const empty = document.createElement("div");
            empty.className = "empty-playlist";
            const icon = document.createElement("div");
            icon.className = "empty-icon";
            icon.textContent = "♫";
            const title = document.createElement("h3");
            title.textContent = this.playlist.length ? "No matching music" : "Your playlist is waiting";
            const description = document.createElement("p");
            description.textContent = this.playlist.length
                ? "Try another search keyword."
                : "No approved tracks were found in the music database.";
            empty.append(icon, title, description);
            container.appendChild(empty);
            this.updatePlaylistInformation();
            return;
        }

        this.filteredTracks.forEach(({ track, index }) => {
            const row = document.createElement("div");
            row.className = "track-row";
            if (index === this.currentIndex) row.classList.add("playing");

            const number = document.createElement("span");
            number.className = "track-number";
            number.textContent = index === this.currentIndex && this.isPlaying ? "♫" : String(index + 1);

            const info = document.createElement("div");
            info.className = "track-row-info";
            const title = document.createElement("div");
            title.className = "track-row-title";
            title.textContent = track.title;
            const artist = document.createElement("div");
            artist.className = "track-row-artist";
            artist.textContent = track.artist;
            info.append(title, artist);

            const duration = document.createElement("span");
            duration.className = "track-row-duration";
            duration.textContent = this.formatTime(track.duration);

            row.append(number, info, duration);
            row.addEventListener("click", () => this.selectTrack(index, true));
            container.appendChild(row);
        });
        this.updatePlaylistInformation();
    }

    sortPlaylist() {
        const current = this.playlist[this.currentIndex];
        this.playlist.sort((a, b) => a.title.localeCompare(b.title, "ko"));
        if (current) this.currentIndex = this.playlist.indexOf(current);
        this.elements.sortButton.textContent = "TITLE ✓";
        this.renderPlaylist();
    }

    updatePlayButton() {
        this.elements.playButton.textContent = this.isPlaying ? "Ⅱ" : "▶";
        this.elements.playButton.setAttribute("aria-label", this.isPlaying ? "일시정지" : "재생");
        this.renderPlaylist();
    }

    formatTime(seconds) {
        if (!Number.isFinite(seconds) || seconds < 0) return "00:00";
        const minutes = Math.floor(seconds / 60);
        const remainder = Math.floor(seconds % 60);
        return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
    }

    initializeSnow() {
        const container = this.elements.snowContainer;
        const symbols = ["❄", "✧", "·"];
        for (let i = 0; i < 35; i++) {
            const flake = document.createElement("span");
            flake.className = "snowflake";
            flake.textContent = symbols[Math.floor(Math.random() * symbols.length)];
            flake.style.left = `${Math.random() * 100}%`;
            flake.style.animationDuration = `${8 + Math.random() * 14}s`;
            flake.style.animationDelay = `${Math.random() * 15}s`;
            flake.style.fontSize = `${7 + Math.random() * 12}px`;
            container.appendChild(flake);
        }
    }

    initializeDate() {
        this.elements.currentDate.textContent = new Date().toLocaleDateString("en-US", {
            month: "long", day: "numeric"
        }).toUpperCase();
    }

    showMessage(message) {
        console.info(`[Christmas Player] ${message}`);
    }
}

document.addEventListener("DOMContentLoaded", () => {
    window.christmasPlayer = new ChristmasPlayer();
});
