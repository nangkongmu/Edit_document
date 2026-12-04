import pytest

from edit_document.config import Limits
from edit_document.reader import (
    ArchiveTooLarge,
    CorruptDocument,
    EncodingNotDetected,
    FileTooLarge,
    TextTooLong,
    TooManyPages,
    UnsupportedFormat,
    document_from_text,
    read_bytes,
    read_document,
)
from helpers import make_docx, make_pdf

# ---------------------------------------------------------------- TXT


def test_txt_utf8(novel_path):
    doc = read_document(novel_path, "D1")
    assert doc.fmt == "txt"
    assert doc.label == "novel_sample"
    assert "민수는 갈색 눈" in doc.text
    assert "\r" not in doc.text


def test_txt_encodings():
    s = "민수는 갈색 눈을 가졌다.\r\n둘째 줄"
    for data in (s.encode("utf-8-sig"), s.encode("cp949"), s.encode("utf-16")):
        doc = read_bytes(data, "txt", "D1", "t")
        assert doc.text == "민수는 갈색 눈을 가졌다.\n둘째 줄"


def test_txt_nfd_is_normalized():
    import unicodedata
    nfd = unicodedata.normalize("NFD", "민수")
    assert document_from_text(nfd, "D1").text == "민수"


def test_txt_unknown_encoding():
    with pytest.raises(EncodingNotDetected):
        read_bytes(b"\xff\xfe\x41", "txt", "D1", "t")  # utf-16 BOM 이지만 홀수 바이트


# ---------------------------------------------------------------- 형식·크기 제한


def test_unsupported_extension(tmp_path):
    p = tmp_path / "secret_name.hwp"
    p.write_bytes(b"dummy")
    with pytest.raises(UnsupportedFormat) as e:
        read_document(p, "D1")
    assert "secret_name" not in str(e.value)    # 오류 메시지에 파일명 없음
    assert "HWP" in str(e.value)


def test_file_too_large(tmp_path):
    p = tmp_path / "big.txt"
    p.write_bytes(b"a" * 2000)
    with pytest.raises(FileTooLarge):
        read_document(p, "D1", limits=Limits(max_file_bytes=1000))


def test_text_too_long():
    with pytest.raises(TextTooLong):
        read_bytes(b"a" * 500, "txt", "D1", "t", Limits(max_chars=100))


# ---------------------------------------------------------------- DOCX


def test_docx_paragraphs_and_table(tmp_path):
    p = tmp_path / "report.docx"
    p.write_bytes(make_docx(["첫 문단입니다.", "둘째 문단입니다."],
                            table=[["항목", "금액"], ["용역비", "1,200만 원"]]))
    doc = read_document(p, "D1")
    lines = doc.text.split("\n")
    assert lines[0] == "첫 문단입니다."
    assert lines[1] == "둘째 문단입니다."
    assert "용역비\t1,200만 원" in lines


def test_docx_zip_bomb_rejected():
    data = make_docx(["x"])
    with pytest.raises(ArchiveTooLarge):
        read_bytes(data, "docx", "D1", "t", Limits(max_docx_uncompressed_bytes=1000))


def test_docx_corrupt():
    with pytest.raises(CorruptDocument):
        read_bytes(b"PK\x03\x04 not really a zip", "docx", "D1", "t")
    with pytest.raises(CorruptDocument):
        read_bytes(b"plain text pretending", "docx", "D1", "t")


# ---------------------------------------------------------------- PDF


def test_pdf_pages():
    data = make_pdf([["Page one line."], ["Page two line A.", "Page two line B."]])
    doc = read_bytes(data, "pdf", "D1", "t")
    assert doc.fmt == "pdf"
    assert len(doc.page_starts) == 2
    second = doc.text.index("Page two")
    assert doc.page_of(0) == 1
    assert doc.page_of(second) == 2


def test_pdf_too_many_pages():
    data = make_pdf([["a"], ["b"], ["c"]])
    with pytest.raises(TooManyPages):
        read_bytes(data, "pdf", "D1", "t", Limits(max_pdf_pages=2))


def test_pdf_corrupt():
    with pytest.raises(CorruptDocument):
        read_bytes(b"%PDF-1.4\ngarbage", "pdf", "D1", "t")
    with pytest.raises(CorruptDocument):
        read_bytes(b"not a pdf", "pdf", "D1", "t")
