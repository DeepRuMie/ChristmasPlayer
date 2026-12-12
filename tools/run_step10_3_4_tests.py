"""전체 회귀 테스트를 프로젝트 내부의 독립 임시 경로에서 실행한다."""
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
    # 기존 테스트가 사용하는 TemporaryDirectory의 기본 위치만 변경함
    with tempfile.TemporaryDirectory(prefix='regression_', dir=base) as directory:
        tempfile.tempdir = directory
        for name in ('TMP', 'TEMP', 'TMPDIR'):
            os.environ[name] = directory
        suite = unittest.defaultTestLoader.discover(str(root / 'tests'), pattern='test_*.py')
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
