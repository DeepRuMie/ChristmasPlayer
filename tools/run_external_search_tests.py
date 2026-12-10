"""사용자 PC에서 외부 검색과 직접 영향받는 기존 API만 격리 재검증한다."""
import os
from pathlib import Path
import tempfile
import unittest


def main():
    root = Path(__file__).resolve().parent.parent
    base = root / 'tests' / 'temp'
    if base.is_symlink() or base.resolve().parent != (root / 'tests').resolve():
        raise RuntimeError('테스트 임시 경로가 올바르지 않습니다.')
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='search_regression_', dir=base) as directory:
        tempfile.tempdir = directory
        for name in ('TMP', 'TEMP', 'TMPDIR'):
            os.environ[name] = directory
        suite = unittest.TestSuite()
        for pattern in ('test_external_music_search.py', 'test_frontend_backend_partial.py'):
            suite.addTests(unittest.TestLoader().discover(str(root / 'tests'), pattern=pattern))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
