"""3단계 저장소: 추출한 사실을 세션 동안 SQLite 메모리 DB에 보관한다.

- 기본은 ':memory:' — 프로그램을 닫으면 사라진다 (기획서 7-1).
- 원문 전체는 저장하지 않는다. 사실(대상·항목·값·위치)과 근거 문장만 둔다.
- 저장 기능(SQLCipher 암호화 파일 DB)은 별도 단계에서 추가한다. 그때도 이 클래스의 메서드는 그대로 쓴다.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable, Sequence

from .models import CandidatePair, Document, Fact, Location

_SCHEMA = """
CREATE TABLE documents (
    seq      INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id   TEXT NOT NULL UNIQUE,
    label    TEXT NOT NULL,
    fmt      TEXT NOT NULL,
    chars    INTEGER NOT NULL,
    reference INTEGER NOT NULL DEFAULT 0      -- 설정(기준) 문서: 읽는 순서에서 원고보다 앞 (소설 v4)
);
CREATE TABLE facts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id        TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    subject       TEXT NOT NULL,
    attribute     TEXT NOT NULL,
    value         TEXT NOT NULL,
    normalized    TEXT,
    evidence      TEXT NOT NULL,
    confidence    REAL NOT NULL,
    extractor     TEXT NOT NULL,
    start         INTEGER NOT NULL,
    "end"         INTEGER NOT NULL,
    line          INTEGER NOT NULL,
    paragraph     INTEGER NOT NULL,
    sentence      INTEGER NOT NULL,
    chapter       INTEGER,
    chapter_title TEXT,
    page          INTEGER,
    qualifier     TEXT,
    value_start   INTEGER,
    value_end     INTEGER
);
CREATE INDEX idx_facts_subject_attr ON facts(subject, attribute, qualifier);
CREATE INDEX idx_facts_doc ON facts(doc_id, start);
"""

# 읽는 순서: 설정(기준) 문서가 먼저, 그다음 올린 순서
_READING_ORDER = "d.reference DESC, d.seq"

_FACT_COLS = (
    "f.id, f.doc_id, f.subject, f.attribute, f.value, f.normalized, f.evidence, f.confidence, "
    'f.extractor, f.start, f."end", f.line, f.paragraph, f.sentence, f.chapter, f.chapter_title, f.page, '
    "f.qualifier, f.value_start, f.value_end"
)


class FactStore:
    def __init__(self, path: str = ":memory:") -> None:
        if path != ":memory:":
            # 평문 파일 DB 금지: 파일 저장은 SQLCipher 단계에서만 허용한다.
            raise ValueError("현재 버전은 메모리 DB만 지원합니다 (파일 저장은 암호화 단계에서 추가).")
        # 한 세션은 한 번에 한 스레드만 쓴다. BYOK 화면은 단계(읽기→추출→판정)마다 다른 작업 스레드에서
        # 차례로 쓰므로(동시에 쓰지 않음) 만든 스레드 확인은 끈다.
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(_SCHEMA)

    # ------------------------------------------------------------ 수명

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "FactStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ 문서

    def add_document(self, doc: Document, reference: bool = False) -> None:
        """reference=True 는 설정(기준) 문서: 올린 순서와 상관없이 읽는 순서의 맨 앞에 둔다."""
        with self._db:
            self._db.execute(
                "INSERT INTO documents (doc_id, label, fmt, chars, reference) VALUES (?, ?, ?, ?, ?)",
                (doc.doc_id, doc.label, doc.fmt, len(doc.text), int(reference)),
            )

    def reference_ids(self) -> set[str]:
        return {r[0] for r in self._db.execute("SELECT doc_id FROM documents WHERE reference = 1")}

    def reading_order(self) -> dict[str, int]:
        """문서별 읽는 순서 (0부터). 설정 문서가 먼저, 그다음 올린 순서."""
        rows = self._db.execute(f"SELECT d.doc_id FROM documents d ORDER BY {_READING_ORDER}")
        return {doc_id: i for i, (doc_id,) in enumerate(rows)}

    def documents(self) -> list[tuple[str, str, str]]:
        """(doc_id, label, fmt) 목록, 올린 순서대로."""
        return list(self._db.execute("SELECT doc_id, label, fmt FROM documents ORDER BY seq"))

    def label_of(self, doc_id: str) -> str | None:
        row = self._db.execute("SELECT label FROM documents WHERE doc_id = ?", (doc_id,)).fetchone()
        return row[0] if row else None

    def remove_document(self, doc_id: str) -> None:
        with self._db:
            self._db.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))

    def delete_facts(self) -> None:
        """사실만 모두 지운다 (문서 목록은 그대로). 이름이 늘어 다시 뽑을 때 쓴다."""
        with self._db:
            self._db.execute("DELETE FROM facts")

    def clear(self) -> None:
        """전체 삭제 (세션 초기화)."""
        with self._db:
            self._db.execute("DELETE FROM facts")
            self._db.execute("DELETE FROM documents")

    # ------------------------------------------------------------ 사실

    def add_facts(self, facts: Iterable[Fact]) -> list[Fact]:
        """사실을 저장하고, fact_id 가 채워진 사본을 돌려준다."""
        saved: list[Fact] = []
        with self._db:
            for f in facts:
                loc = f.location
                cur = self._db.execute(
                    'INSERT INTO facts (doc_id, subject, attribute, value, normalized, evidence, '
                    'confidence, extractor, start, "end", line, paragraph, sentence, chapter, '
                    "chapter_title, page, qualifier, value_start, value_end) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (loc.doc_id, f.subject, f.attribute, f.value, f.normalized, f.evidence,
                     f.confidence, f.extractor, loc.start, loc.end, loc.line, loc.paragraph,
                     loc.sentence, loc.chapter, loc.chapter_title, loc.page,
                     f.qualifier, f.value_start, f.value_end),
                )
                saved.append(_with_id(f, cur.lastrowid))
        return saved

    def facts(
        self,
        subject: str | None = None,
        attribute: str | None = None,
        doc_id: str | None = None,
    ) -> list[Fact]:
        """조건에 맞는 사실을 문서 순서 → 본문 위치 순서로 돌려준다."""
        where, args = [], []
        if subject is not None:
            where.append("f.subject = ?")
            args.append(subject)
        if attribute is not None:
            where.append("f.attribute = ?")
            args.append(attribute)
        if doc_id is not None:
            where.append("f.doc_id = ?")
            args.append(doc_id)
        sql = (
            f"SELECT {_FACT_COLS} FROM facts f JOIN documents d ON d.doc_id = f.doc_id"
            + (" WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY {_READING_ORDER}, f.start, f.id"
        )
        return [_row_to_fact(r) for r in self._db.execute(sql, args)]

    def get_fact(self, fact_id: int) -> Fact | None:
        row = self._db.execute(f"SELECT {_FACT_COLS} FROM facts f WHERE f.id = ?", (fact_id,)).fetchone()
        return _row_to_fact(row) if row else None

    def subjects(self) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT DISTINCT subject FROM facts ORDER BY subject")]

    def attributes(self, subject: str | None = None) -> list[str]:
        if subject is None:
            rows = self._db.execute("SELECT DISTINCT attribute FROM facts ORDER BY attribute")
        else:
            rows = self._db.execute(
                "SELECT DISTINCT attribute FROM facts WHERE subject = ? ORDER BY attribute", (subject,)
            )
        return [r[0] for r in rows]

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]

    # ------------------------------------------------------------ 4단계 후보 추리기

    def candidate_pairs(self, timeline_attributes: Sequence[str] = (),
                        progression_attributes: Sequence[str] = ()) -> list[CandidatePair]:
        """같은 (대상, 항목, 측정 대상)인데 비교값이 다른 묶음에서, 값마다 첫 등장끼리 짝짓는다.

        같은 값이 여러 번 나오면 첫 등장을 대표로 쓰고 나머지는 *_others 에 담는다
        → 판정 호출 수 = (서로 다른 값 개수)C2 로 줄어든다.
        timeline_attributes 항목(예: "3년 후")은 서로 비교하지 않고, 각 쌍의 sequence 에 끼워 넣는다.
        progression_attributes 항목(예: 나이)은 값이 같아도 사이에 시간이 흘렀으면 짝을 만든다
        (3년 뒤에도 같은 나이 → 판정 단계에서 확인).
        """
        tl = tuple(timeline_attributes)
        marks = ",".join("?" * len(tl))
        exclude = f"WHERE attribute NOT IN ({marks}) " if tl else ""
        keys = self._db.execute(
            "SELECT subject, attribute, IFNULL(qualifier, '') AS q FROM facts "
            + exclude +
            "GROUP BY subject, attribute, q "
            "HAVING COUNT(DISTINCT IFNULL(normalized, value)) > 1",
            tl,
        ).fetchall()
        prog = tuple(progression_attributes)
        if prog and tl:
            seen_keys = set(keys)
            keys += [k for k in self._db.execute(
                "SELECT subject, attribute, IFNULL(qualifier, '') AS q FROM facts "
                f"WHERE attribute IN ({','.join('?' * len(prog))}) "
                "GROUP BY subject, attribute, q HAVING COUNT(*) > 1", prog).fetchall()
                if tuple(k) not in seen_keys]
        seq = self.reading_order()

        def order(f: Fact) -> tuple[int, int, int]:
            return (seq.get(f.location.doc_id, 0), f.location.start, f.fact_id or 0)

        timeline: list[Fact] = []
        if tl:
            timeline = _merge_repeated_jumps(sorted((_row_to_fact(r) for r in self._db.execute(
                f"SELECT {_FACT_COLS} FROM facts f WHERE f.attribute IN ({marks})", tl)), key=order))
        pairs: list[CandidatePair] = []
        for subject, attribute, q in keys:
            rows = self._db.execute(
                f"SELECT {_FACT_COLS} FROM facts f JOIN documents d ON d.doc_id = f.doc_id "
                "WHERE f.subject = ? AND f.attribute = ? AND IFNULL(f.qualifier, '') = ? "
                f"ORDER BY {_READING_ORDER}, f.start, f.id",
                (subject, attribute, q),
            )
            by_value: dict[str, list[Fact]] = {}
            for r in rows:
                f = _row_to_fact(r)
                by_value.setdefault(f.compare_value, []).append(f)
            groups = list(by_value.values())
            if attribute in prog:
                # 같은 값인데 사이에 시간이 흐른 경우: 첫 등장 ↔ 시간 흐름 뒤 첫 등장
                for g in groups:
                    g_sorted = sorted(g, key=order)
                    first = g_sorted[0]
                    after = next((f for f in g_sorted[1:]
                                  if any(order(first) < order(t) < order(f) for t in timeline)), None)
                    if after is not None:
                        rest = tuple(x for x in g_sorted if x is not first and x is not after)
                        span = sorted([*g_sorted, *[t for t in timeline
                                                    if order(first) < order(t) < order(g_sorted[-1])]], key=order)
                        pairs.append(CandidatePair(a=first, b=after, a_others=rest, sequence=tuple(span)))
            for i in range(len(groups)):
                for j in range(i + 1, len(groups)):
                    a, b = groups[i], groups[j]
                    both = sorted([*a, *b], key=order)
                    lo, hi = order(both[0]), order(both[-1])
                    between = [t for t in timeline if lo < order(t) < hi]
                    pairs.append(CandidatePair(a=a[0], b=b[0], a_others=tuple(a[1:]), b_others=tuple(b[1:]),
                                               sequence=tuple(sorted([*both, *between], key=order))))
        pairs.sort(key=lambda p: (seq.get(p.a.location.doc_id, 0), p.a.location.start))
        return pairs


# 같은 시간 흐름을 머리말과 본문에서 두 번 쓴 경우 ("3년 후" / "3년이 흘렀다.")는 한 번으로 센다:
# 같은 문서에서 이 문단 수 안에 같은 값이 바로 다시 나오면 앞의 것만 쓴다 (소설 v4).
REPEATED_JUMP_PARAGRAPHS = 2


def _merge_repeated_jumps(timeline: list[Fact]) -> list[Fact]:
    kept: list[Fact] = []
    for t in timeline:
        prev = kept[-1] if kept else None
        if (prev is not None and prev.location.doc_id == t.location.doc_id
                and prev.compare_value == t.compare_value
                and 0 <= t.location.paragraph - prev.location.paragraph <= REPEATED_JUMP_PARAGRAPHS):
            continue
        kept.append(t)
    return kept


def _with_id(f: Fact, fact_id: int | None) -> Fact:
    from dataclasses import replace
    return replace(f, fact_id=fact_id)


def _row_to_fact(r: tuple) -> Fact:
    (fid, doc_id, subject, attribute, value, normalized, evidence, confidence, extractor,
     start, end, line, paragraph, sentence, chapter, chapter_title, page,
     qualifier, value_start, value_end) = r
    return Fact(
        subject=subject,
        attribute=attribute,
        value=value,
        normalized=normalized,
        evidence=evidence,
        confidence=confidence,
        extractor=extractor,
        fact_id=fid,
        qualifier=qualifier,
        value_start=value_start,
        value_end=value_end,
        location=Location(
            doc_id=doc_id, start=start, end=end, line=line, paragraph=paragraph,
            sentence=sentence, chapter=chapter, chapter_title=chapter_title, page=page,
        ),
    )
