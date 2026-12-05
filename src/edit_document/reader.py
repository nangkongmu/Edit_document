"""1단계 입력: TXT / DOCX / PDF 문서 읽기 (기획서 7-2 '문서 파싱').

- 허용 형식은 TXT, DOCX, PDF 뿐이다. 확장자와 파일 시그니처를 함께 확인한다.
- 파일 크기, PDF 페이지 수, DOCX 압축 해제 총량, 텍스트 길이, 처리 시간을 제한한다.
- (6단계 보안 점검) DOCX·PDF 해석은 별도 프로세스에서 한다. 제한 시간이 지나면 그 프로세스를 강제로 끝낸다
  — 악성 페이지 하나가 해석기 안에서 오래 걸려도 앱이 멈추지 않는다. 데이터는 파이프로만 주고받는다 (임시 파일 없음).
- 매크로·첨부 파일은 실행하지 않는다 (텍스트만 읽음). 임시 파일을 만들지 않는다.
- 오류 메시지에는 파일명·본문을 넣지 않는다.
"""

from __future__ import annotations

import dataclasses
import io
import json
import logging
import subprocess
import sys
import time
import unicodedata
import zipfile
from pathlib import Path

from .config import ALLOWED_EXTENSIONS, DEFAULT_LIMITS, Limits
from .log import log_event
from .models import Document


# ---------------------------------------------------------------- 오류

class DocumentError(Exception):
    """문서를 읽을 수 없을 때. 메시지는 사용자에게 그대로 보여 줄 수 있는 한국어."""


class UnsupportedFormat(DocumentError):
    pass


class FileTooLarge(DocumentError):
    pass


class TooManyPages(DocumentError):
    pass


class ArchiveTooLarge(DocumentError):
    pass


class TextTooLong(DocumentError):
    pass


class ReadTimeout(DocumentError):
    pass


class CorruptDocument(DocumentError):
    pass


class EncryptedDocument(DocumentError):
    pass


class EncodingNotDetected(DocumentError):
    pass


# ---------------------------------------------------------------- 공개 함수

def read_document(
    path: str | Path,
    doc_id: str,
    label: str | None = None,
    limits: Limits = DEFAULT_LIMITS,
) -> Document:
    """파일을 읽어 Document 로 돌려준다. 실패하면 DocumentError 하위 예외."""
    p = Path(path)
    ext = p.suffix.lower()
    try:
        if ext not in ALLOWED_EXTENSIONS:
            raise UnsupportedFormat(
                "지원하지 않는 형식입니다. TXT, DOCX, PDF 파일만 열 수 있습니다. "
                "(HWP는 PDF나 DOCX로 변환해 주세요)"
            )
        if not p.is_file():
            raise DocumentError("파일을 찾을 수 없습니다.")
        size = p.stat().st_size
        if size > limits.max_file_bytes:
            raise FileTooLarge(
                f"파일이 너무 큽니다. 최대 {limits.max_file_bytes // (1024 * 1024)}MB까지 열 수 있습니다."
            )
        data = p.read_bytes()
        return read_bytes(data, ext.lstrip("."), doc_id, label or p.stem, limits)
    except DocumentError as e:
        log_event("read.error", level=logging.WARNING, kind=type(e).__name__)
        raise


def read_bytes(
    data: bytes,
    fmt: str,
    doc_id: str,
    label: str,
    limits: Limits = DEFAULT_LIMITS,
) -> Document:
    """메모리의 바이트를 읽는다 (GUI 업로드·테스트용)."""
    started = time.monotonic()
    if len(data) > limits.max_file_bytes:
        raise FileTooLarge(
            f"파일이 너무 큽니다. 최대 {limits.max_file_bytes // (1024 * 1024)}MB까지 열 수 있습니다."
        )
    page_starts: tuple[int, ...] = ()
    if fmt == "txt":
        text = _read_txt(data)
    elif fmt in ("docx", "pdf"):
        text, page_starts = _parse_isolated(fmt, data, limits)
    else:
        raise UnsupportedFormat("지원하지 않는 형식입니다. TXT, DOCX, PDF 파일만 열 수 있습니다.")

    if len(text) > limits.max_chars:
        raise TextTooLong(f"문서가 너무 깁니다. 최대 {limits.max_chars:,}자까지 분석할 수 있습니다.")

    elapsed_ms = int((time.monotonic() - started) * 1000)
    log_event("read.done", fmt=fmt, chars=len(text), pages=len(page_starts), ms=elapsed_ms)
    return Document(doc_id=doc_id, label=label, fmt=fmt, text=text, page_starts=page_starts)


def document_from_text(text: str, doc_id: str, label: str = "", limits: Limits = DEFAULT_LIMITS) -> Document:
    """붙여 넣은 텍스트로 Document 를 만든다."""
    text = normalize_text(text)
    if len(text) > limits.max_chars:
        raise TextTooLong(f"문서가 너무 깁니다. 최대 {limits.max_chars:,}자까지 분석할 수 있습니다.")
    return Document(doc_id=doc_id, label=label or doc_id, fmt="txt", text=text)


def normalize_text(text: str) -> str:
    """줄바꿈 통일 + 한글 조합형(NFD) → 완성형(NFC). 위치 계산은 정규화 후 텍스트 기준."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", "")
    return unicodedata.normalize("NFC", text)


# ---------------------------------------------------------------- 격리된 해석 (6단계)

_ERRORS: dict[str, type[DocumentError]] = {}      # 아래에서 채움: 예외 이름 → 클래스

WORKER_FLAG = "--edit-document-parse-worker"
"""설치 파일(PyInstaller)에서 같은 실행 파일을 작업 프로세스로 띄울 때 주는 인자. 진입 스크립트가 이 인자를 보면
화면을 열지 않고 `_parse_worker.main()` 만 실행한다 (app/desktop.py)."""


def worker_command(frozen: bool | None = None, executable: str | None = None) -> list[str]:
    """작업 프로세스를 띄울 명령.

    - 개발판: `python -m edit_document._parse_worker`
    - 설치 파일: `sys.executable` 이 앱 실행 파일 자체이므로 `앱.exe --edit-document-parse-worker`
    """
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    exe = executable or sys.executable
    if frozen:
        return [exe, WORKER_FLAG]
    return [exe, "-m", "edit_document._parse_worker"]


def _parse_isolated(fmt: str, data: bytes, limits: Limits) -> tuple[str, tuple[int, ...]]:
    """DOCX·PDF 를 작업 프로세스(_parse_worker)에서 해석한다. 제한 시간이 지나면 프로세스를 끝내고 ReadTimeout.

    multiprocessing(spawn)은 Streamlit 처럼 실행 파일로 시작한 앱에서 주 모듈을 다시 실행해 쓰지 않는다.
    설치 파일에서는 `worker_command()` 가 같은 실행 파일에 작업 모드 인자를 준다.
    """
    header = json.dumps({"fmt": fmt, "limits": dataclasses.asdict(limits)}).encode("utf-8")
    payload = len(header).to_bytes(4, "big") + header + data
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)          # Windows: 콘솔 창을 띄우지 않음
    try:
        done = subprocess.run(
            worker_command(),
            input=payload, capture_output=True, timeout=limits.max_seconds, creationflags=flags,
        )
    except subprocess.TimeoutExpired as e:                     # run() 이 작업 프로세스를 끝낸다
        raise ReadTimeout("문서를 읽는 데 시간이 너무 오래 걸려 중단했습니다.") from e
    except OSError as e:
        raise DocumentError("문서를 읽을 작업을 시작하지 못했습니다. 프로그램을 다시 실행해 주세요.") from e
    # stderr 는 버린다: 해석기 경고에 본문 조각이 섞일 수 있다
    try:
        result = json.loads(done.stdout.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise CorruptDocument("문서를 읽는 중 해석기가 멈췄습니다. 손상된 파일일 수 있습니다.") from e
    if result.get("ok"):
        return result["text"], tuple(result["starts"])
    raise _ERRORS.get(result.get("error", ""), CorruptDocument)(
        result.get("message") or "문서를 읽을 수 없습니다.")


# ---------------------------------------------------------------- 형식별 구현

def _read_txt(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates = ("utf-16",)
    else:
        candidates = ("utf-8-sig", "cp949")   # 한국어 메모장 옛 기본값(ANSI) 대응
    for enc in candidates:
        try:
            return normalize_text(data.decode(enc))
        except UnicodeDecodeError:
            continue
    raise EncodingNotDetected("글자 인코딩을 알 수 없습니다. UTF-8로 저장한 뒤 다시 열어 주세요.")


def _check_time(started: float, limits: Limits) -> None:
    if time.monotonic() - started > limits.max_seconds:
        raise ReadTimeout("문서를 읽는 데 시간이 너무 오래 걸려 중단했습니다.")


def _read_docx(data: bytes, limits: Limits, started: float) -> str:
    if not data.startswith(b"PK\x03\x04"):
        raise CorruptDocument("DOCX 파일 형식이 올바르지 않습니다.")
    # 압축 폭탄 방어: python-docx 가 풀기 전에 zip 목차로 총량을 먼저 확인한다.
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > limits.max_docx_entries:
                raise ArchiveTooLarge("DOCX 내부 구성 파일이 너무 많습니다.")
            if sum(i.file_size for i in infos) > limits.max_docx_uncompressed_bytes:
                raise ArchiveTooLarge("DOCX 압축을 풀었을 때 크기가 너무 큽니다.")
            if "word/document.xml" not in zf.namelist():
                raise CorruptDocument("DOCX 본문을 찾을 수 없습니다.")
    except zipfile.BadZipFile as e:
        raise CorruptDocument("DOCX 파일이 손상되었습니다.") from e

    import docx  # python-docx (지연 import: 시작 속도)
    from docx.table import Table
    from docx.text.paragraph import Paragraph as DocxParagraph

    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as e:  # python-docx 는 다양한 예외를 던진다
        raise CorruptDocument("DOCX 파일을 열 수 없습니다.") from e

    lines: list[str] = []
    for block in d.iter_inner_content():   # 본문 순서대로 문단·표
        _check_time(started, limits)
        if isinstance(block, DocxParagraph):
            lines.append(block.text)
        elif isinstance(block, Table):
            # 표는 한 행 = 한 줄, 셀은 탭으로 구분 (병합 셀 중복 제거)
            for row in block.rows:
                cells: list[str] = []
                for cell in row.cells:
                    t = cell.text.replace("\n", " ").strip()
                    if not cells or cells[-1] != t:
                        cells.append(t)
                lines.append("\t".join(cells))
            lines.append("")
    return normalize_text("\n".join(lines))


def _read_pdf(data: bytes, limits: Limits, started: float) -> tuple[str, tuple[int, ...]]:
    if not data.lstrip()[:5] == b"%PDF-":
        raise CorruptDocument("PDF 파일 형식이 올바르지 않습니다.")

    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            # 열기 암호 없는(권한 암호만 있는) PDF 는 빈 암호로 풀린다.
            if not reader.decrypt(""):
                raise EncryptedDocument("암호가 걸린 PDF는 열 수 없습니다. 암호를 해제한 뒤 다시 열어 주세요.")
        n_pages = len(reader.pages)
    except DocumentError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError) as e:
        raise CorruptDocument("PDF 파일이 손상되었습니다.") from e

    if n_pages > limits.max_pdf_pages:
        raise TooManyPages(f"PDF 페이지가 너무 많습니다. 최대 {limits.max_pdf_pages}쪽까지 열 수 있습니다.")

    parts: list[str] = []
    starts: list[int] = []
    total = 0
    for page in reader.pages:
        _check_time(started, limits)
        try:
            t = normalize_text(page.extract_text() or "")
        except Exception as e:
            raise CorruptDocument("PDF 페이지를 읽을 수 없습니다.") from e
        starts.append(total)
        parts.append(t)
        total += len(t) + 1            # 페이지 사이 "\n"
        if total > limits.max_chars:
            raise TextTooLong(f"문서가 너무 깁니다. 최대 {limits.max_chars:,}자까지 분석할 수 있습니다.")
    text = "\n".join(parts)
    if not text.strip():
        raise CorruptDocument("PDF에서 글자를 찾지 못했습니다. 스캔 이미지 PDF는 지원하지 않습니다.")
    return text, tuple(starts)


_ERRORS.update({c.__name__: c for c in (
    DocumentError, UnsupportedFormat, FileTooLarge, TooManyPages, ArchiveTooLarge, TextTooLong,
    ReadTimeout, CorruptDocument, EncryptedDocument, EncodingNotDetected)})
