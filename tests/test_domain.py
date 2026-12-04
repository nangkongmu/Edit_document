import copy

import pytest

from edit_document.domain import DomainPack, DomainPackError
from helpers import NOVEL_PACK_DICT


def _pack(**changes):
    d = copy.deepcopy(NOVEL_PACK_DICT)
    d.update(changes)
    return d


def test_valid_pack():
    pack = DomainPack.from_dict(NOVEL_PACK_DICT)
    assert pack.id == "novel_test"
    assert [a.id for a in pack.attributes] == ["eye_color", "age"]
    assert pack.attribute("age").value_type == "number"
    assert pack.canonical_subject("민수 씨") == "민수"
    assert pack.canonical_subject("김민수") == "민수"
    assert pack.canonical_subject("지은") == "지은"


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "Bad Id"},
        {"name": ""},
        {"version": 0},
        {"attributes": []},
        {"attributes": [{"id": "a", "label": "A", "value_type": "colour"}]},
        {"attributes": [{"id": "a", "label": "A", "patterns": ["(no value group)"]}]},
        {"attributes": [{"id": "a", "label": "A", "patterns": ["(?P<value>[unclosed"]}]},
        {"attributes": [{"id": "a", "label": "A"}, {"id": "a", "label": "B"}]},
        {"attributes": [{"id": "a", "label": "A", "typo_key": 1}]},
        {"unknown_top_key": 1},
        {"section_patterns": ["(broken"]},
        {"schema": 99},
    ],
)
def test_invalid_pack(changes):
    with pytest.raises(DomainPackError):
        DomainPack.from_dict(_pack(**changes))
