"""0단계 완료 기준: pytest 1개 통과 + 빈 앱 실행."""

import edit_document
from edit_document.__main__ import main


def test_version():
    assert edit_document.__version__ == "0.3.0"


def test_empty_app_runs(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "문서는 이 PC에서 처리됩니다" in out
