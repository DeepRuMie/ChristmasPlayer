"use strict";

// 음원 데이터베이스와 실제 음원 파일의 위치를 관리합니다.
class AudioProvider {
    constructor() {
        this.config = {
            // 프론트엔드 폴더를 기준으로 한 데이터 파일 경로
            songsJsonUrl: "../../data/songs.json",
            playlistsJsonUrl: "../../data/playlists.json",

            // 실제 음원 파일이 저장된 기본 경로
            audioBaseUrl: "../../audio/original/"
        };
    }

    async fetchJson(url) {
        const response = await fetch(url, { cache: "no-store" });
        if (!response.ok) {
            throw new Error(`데이터 파일을 읽을 수 없습니다: ${url} (${response.status})`);
        }
        return response.json();
    }

    async loadPlaylist() {
        const [songsData, playlistsData] = await Promise.all([
            this.fetchJson(this.config.songsJsonUrl),
            this.fetchJson(this.config.playlistsJsonUrl)
        ]);

        if (!Array.isArray(songsData.songs)) {
            throw new Error("songs.json의 songs 배열을 찾을 수 없습니다.");
        }
        if (!Array.isArray(playlistsData.playlists)) {
            throw new Error("playlists.json의 playlists 배열을 찾을 수 없습니다.");
        }

        const approved = songsData.songs.filter(song =>
            song.review_status === "approved" &&
            song.audio &&
            typeof song.audio.filename === "string"
        );

        const songMap = new Map(approved.map(song => [song.id, song]));
        const selectedPlaylist = playlistsData.playlists[0];

        // 플레이리스트가 있으면 song_ids 순서를 따르고, 없으면 승인곡 전체를 표시합니다.
        const ordered = selectedPlaylist && Array.isArray(selectedPlaylist.song_ids)
            ? selectedPlaylist.song_ids.map(id => songMap.get(id)).filter(Boolean)
            : approved;

        return ordered.map(song => ({
            id: song.id,
            title: song.title,
            artist: song.artist,
            duration: Number(song.audio.duration) || 0,
            audioUrl: this.resolveAudioUrl(song.audio.filename),
            highlight: song.highlight || null,
            analysis: song.analysis || {}
        }));
    }

    resolveAudioUrl(filename) {
        return new URL(
            this.config.audioBaseUrl + encodeURIComponent(filename),
            document.baseURI
        ).href;
    }
}

window.audioProvider = new AudioProvider();
