"""허용된 프론트엔드 및 글꼴 경로만 제공한다."""
from pathlib import Path, PurePosixPath
from fastapi import HTTPException
from fastapi.responses import FileResponse

FRONTEND_SUFFIXES = frozenset({'.html', '.css', '.js', '.mjs', '.png', '.jpg', '.jpeg', '.svg', '.gif', '.webp', '.ico', '.avif'})
FONT_SUFFIXES = frozenset({'.otf', '.ttf', '.woff', '.woff2'})


def serve_file(project_dir, directory, relative, *, font=False):
    # 경로 탈출, 숨김 파일, 심볼릭 링크 및 허용하지 않은 확장자를 차단한다.
    not_found = HTTPException(404, '파일을 찾을 수 없습니다.')
    if not relative or '\\' in relative or ':' in relative or '\x00' in relative:
        raise not_found
    parts = relative.split('/')
    if any(not part or part.startswith('.') for part in parts) or (font and len(parts) != 1):
        raise not_found
    if PurePosixPath(relative).suffix.lower() not in (FONT_SUFFIXES if font else FRONTEND_SUFFIXES):
        raise not_found
    try:
        project = Path(project_dir).resolve(strict=True)
        root = project
        for part in directory:
            root = root / part
            if root.is_symlink():
                raise not_found
        # Windows 디렉터리 접합점 등을 통한 허용 루트 자체의 이탈도 차단한다.
        if root.resolve(strict=True) != root or not root.is_relative_to(project):
            raise not_found
        path = root
        for part in parts:
            path = path / part
            if path.is_symlink():
                raise not_found
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root.resolve(strict=True)) or not resolved.is_file():
            raise not_found
    except (OSError, RuntimeError, ValueError):
        raise not_found from None
    return FileResponse(resolved, headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache'})
