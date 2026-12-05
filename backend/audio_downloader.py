# ============================================================
# 파일명 : audio_downloader.py
# 기능   : 유튜브 음원 자동 확보 및 기존 로컬 다운로드
# ============================================================

import os
import re
import shutil
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from backend.audio_importer import MAX_AUDIO_BYTES


# 기존 로컬 검증 주소 및 외부 다운로드 제한 설정
TEST_PAGE_URL = "http://127.0.0.1:8765/"
TEST_AUDIO_URL = TEST_PAGE_URL + "audio.mp3"
DOWNLOAD_TIMEOUT_MS = 30000
YOUTUBE_TIMEOUT_SECONDS = 300
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "music.youtube.com", "m.youtube.com"}
VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")


class AudioDownloadError(RuntimeError):
    pass


class AudioDownloadTimeout(AudioDownloadError):
    pass


class UnsupportedAudioSource(AudioDownloadError):
    pass


def normalize_youtube_url(url: str) -> str:
    # 동영상 ID만 추출하여 임의 사이트 접근과 재생목록 전체 다운로드를 방지
    try:
        if not isinstance(url, str) or any(ord(char) <= 32 for char in url):
            raise ValueError("잘못된 주소")
        parsed = urlsplit(url)
        if (parsed.scheme not in ("http", "https") or parsed.username is not None
                or parsed.password is not None or parsed.port is not None):
            raise ValueError("지원하지 않는 주소 형식")
        if parsed.hostname in YOUTUBE_HOSTS and parsed.path == "/watch":
            ids = parse_qs(parsed.query).get("v", [])
            video_id = ids[0] if len(ids) == 1 else ""
        elif parsed.hostname in YOUTUBE_HOSTS and parsed.path.startswith("/shorts/"):
            video_id = parsed.path.removeprefix("/shorts/").rstrip("/")
        elif parsed.hostname == "youtu.be":
            video_id = parsed.path.strip("/")
        else:
            raise ValueError("지원하지 않는 주소")
        if not VIDEO_ID_PATTERN.fullmatch(video_id):
            raise ValueError("동영상 ID 오류")
    except (ValueError, TypeError) as error:
        raise UnsupportedAudioSource("유튜브 또는 유튜브 뮤직의 개별 동영상 URL만 지원합니다.") from error
    host = "music.youtube.com" if parsed.hostname == "music.youtube.com" else "www.youtube.com"
    return f"https://{host}/watch?v={video_id}"


def validate_download_source(url: str):
    # 기존 로컬 검증 주소를 유지하고 유튜브 단일 동영상만 추가 허용
    if url != TEST_AUDIO_URL:
        normalize_youtube_url(url)


def download_method(url: str) -> str:
    validate_download_source(url)
    return "playwright" if url == TEST_AUDIO_URL else "yt-dlp"


def download_youtube_mp3(url: str, partial: Path):
    # 사용 권한이 있는 음원에 대해 검증된 명령행 다운로드 방식 사용
    normalized_url = normalize_youtube_url(url)
    partial = Path(partial).resolve()
    for program in ("deno", "ffmpeg", "ffprobe"):
        if shutil.which(program) is None:
            raise AudioDownloadError(f"{program} 실행 파일을 찾을 수 없습니다. 서버의 PATH를 확인하세요.")

    try:
        # 곡마다 별도 임시 폴더 사용: 변환 전 파일과 실패 파일은 작업 종료 시 정리
        with TemporaryDirectory(prefix="youtube_download_", dir=partial.parent) as work:
            work_dir = Path(work)
            output = work_dir / "source.mp3"
            command = [
                sys.executable, "-m", "yt_dlp",
                "--ignore-config", "--no-playlist",
                "--extract-audio", "--audio-format", "mp3", "--audio-quality", "0",
                "--max-filesize", str(MAX_AUDIO_BYTES), "--no-progress",
                "--output", str(work_dir / "source.%(ext)s"),
                "--", normalized_url
            ]
            # 셸을 거치지 않고 현재 서버의 가상환경으로 실행
            result = subprocess.run(
                command, capture_output=True, encoding="utf-8", errors="replace",
                timeout=YOUTUBE_TIMEOUT_SECONDS, check=False,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"}
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "출력 없음").strip()[-1500:]
                raise AudioDownloadError(f"yt-dlp 다운로드 실패(종료 코드 {result.returncode}): {detail}")
            if not output.is_file() or not 0 < output.stat().st_size <= MAX_AUDIO_BYTES:
                raise AudioDownloadError("MP3 파일이 생성되지 않았거나 허용 용량을 초과했습니다.")
            # 최종 등록은 기존 publish_mp3 함수의 실제 디코딩 검사 이후 수행
            os.replace(output, partial)
    except subprocess.TimeoutExpired as error:
        raise AudioDownloadTimeout("유튜브 음원 다운로드 및 변환 제한 시간이 초과되었습니다.") from error
    except OSError as error:
        raise AudioDownloadError(f"yt-dlp 실행 또는 임시 파일 처리 실패: {error}") from error


def download_mp3(url: str, partial: Path, *, executable_path=None):
    # 외부 유튜브 음원은 yt-dlp로 처리하고 기존 로컬 Playwright 기능은 유지
    validate_download_source(url)
    if url != TEST_AUDIO_URL:
        return download_youtube_mp3(url, partial)
    partial = Path(partial).resolve()
    try:
        # 브라우저의 임시 다운로드 파일도 별도 작업 폴더에서 관리
        with TemporaryDirectory(prefix="browser_download_", dir=partial.parent) as work:
            with sync_playwright() as playwright:
                options = {"headless": True, "downloads_path": work}
                # 검증 환경에서 이미 설치된 Chromium을 사용할 수 있도록 선택 인자 제공
                if executable_path is not None:
                    options["executable_path"] = str(executable_path)
                browser = playwright.chromium.launch(**options)
                try:
                    context = browser.new_context(accept_downloads=True, service_workers="block")
                    try:
                        # 로컬 검증 주소 외의 요청은 차단
                        def handle_route(route):
                            if route.request.url in (TEST_PAGE_URL, TEST_AUDIO_URL) and route.request.method == "GET":
                                route.continue_()
                            else:
                                route.abort()

                        context.route("**/*", handle_route)
                        page = context.new_page()
                        # 동일 출처의 로컬 검증 페이지에서 다운로드 시작
                        response = page.goto(TEST_PAGE_URL, wait_until="domcontentloaded", timeout=DOWNLOAD_TIMEOUT_MS)
                        if response is None or not response.ok or page.url != TEST_PAGE_URL:
                            raise AudioDownloadError("로컬 음원 검증 페이지 접속에 실패했습니다.")
                        with page.expect_download(timeout=DOWNLOAD_TIMEOUT_MS) as event:
                            page.locator("#download").click(timeout=DOWNLOAD_TIMEOUT_MS)
                        download = event.value
                        if download.url != TEST_AUDIO_URL:
                            download.cancel()
                            raise AudioDownloadError("예상하지 못한 다운로드 주소입니다.")
                        download.save_as(str(partial))
                        if download.failure() is not None:
                            raise AudioDownloadError("브라우저 다운로드에 실패했습니다.")
                    finally:
                        context.close()
                finally:
                    browser.close()
        # 로컬 검증 서버에서도 허용 용량과 빈 파일 여부를 재확인
        if not partial.is_file() or not 0 < partial.stat().st_size <= MAX_AUDIO_BYTES:
            raise AudioDownloadError("다운로드 파일 용량이 허용 범위를 벗어났습니다.")
    except PlaywrightTimeoutError as error:
        raise AudioDownloadTimeout("음원 다운로드 시작 대기 시간이 초과되었습니다.") from error
    except PlaywrightError as error:
        raise AudioDownloadError(f"브라우저 음원 다운로드 실패: {error}") from error
