"""테스트 전용 도우미: 샘플 DOCX/PDF 생성, 테스트용 추출기·도메인 팩."""

from __future__ import annotations

import io
import re

from edit_document.domain import DomainPack
from edit_document.engines import Extractor
from edit_document.models import Fact, SplitDocument

# ---------------------------------------------------------------- 도메인 팩

NOVEL_PACK_DICT = {
    "id": "novel_test",
    "name": "소설(테스트)",
    "version": 1,
    "attributes": [
        {
            "id": "eye_color",
            "label": "눈 색",
            "value_type": "text",
            "patterns": [r"(?P<subject>[가-힣]{2,4}?)(?:는|은|의|이|가)\s(?P<value>갈색|푸른|검은)\s?눈"],
        },
        {
            "id": "age",
            "label": "나이",
            "value_type": "number",
            "patterns": [r"(?P<value>스무|서른)\s?살"],
        },
    ],
    "aliases": {"민수": ["민수 씨", "김민수"]},
}


def novel_pack() -> DomainPack:
    return DomainPack.from_dict(NOVEL_PACK_DICT)


class PatternExtractor(Extractor):
    """테스트용 최소 추출기: 팩의 정규식을 문장마다 적용한다. (진짜 규칙 추출기는 2a 단계)"""

    name = "test-pattern"

    def __init__(self, default_subject: str = "?") -> None:
        self.default_subject = default_subject

    def extract(self, doc: SplitDocument, pack: DomainPack) -> list[Fact]:
        facts: list[Fact] = []
        compiled = [(a, a.compiled()) for a in pack.attributes]
        for sent in doc.sentences():
            for attr, patterns in compiled:
                for rx in patterns:
                    for m in rx.finditer(sent.text):
                        subject = m.groupdict().get("subject") or self.default_subject
                        facts.append(Fact(subject=subject, attribute=attr.id, value=m.group("value"),
                                          location=sent.location, evidence=sent.text,
                                          extractor=self.name))
        return facts


class NetworkExtractor(Extractor):
    name = "fake-cloud"
    uses_network = True

    def extract(self, doc, pack):  # pragma: no cover - 호출되면 안 됨
        raise AssertionError("로컬 모드에서 호출되면 안 된다")


# ---------------------------------------------------------------- 파일 생성

def make_docx(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    import docx

    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    if table:
        t = d.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_pdf(pages: list[list[str]]) -> bytes:
    """ASCII 글자만 담은 최소 PDF (Helvetica). 한글 PDF 는 폰트 임베딩이 필요해 실제 파일로 따로 확인한다."""

    def esc(s: str) -> str:
        return re.sub(r"([\\()])", r"\\\1", s)

    objs: list[bytes] = []
    n = len(pages)
    page_ids = [3 + i * 2 for i in range(n)]
    font_id = 3 + n * 2
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    for i, lines in enumerate(pages):
        content_id = page_ids[i] + 1
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        ops = ["BT", "/F1 12 Tf", "14 TL", "72 720 Td"]
        for line in lines:
            ops.append(f"({esc(line)}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()
