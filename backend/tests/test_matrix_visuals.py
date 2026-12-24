import pytest

from app.analysis.inline_visuals import checked_visuals, note_evidence_passages
from app.analysis.matrix_visuals import matrix_note_candidate
from app.analysis.visual_pass import _checked_candidates, _focused_guidance, DISCOVERY_GUIDANCE


ANCHOR = "The rectangular table supports distinct operations."
DIMENSIONS = "Table A has dimensions 12×3."
PRESERVE = "A + 2 changes each element."
COLUMNS = "A.sum(axis=1) computes a sum for each row."
ROWS = "A.sum(axis=0) computes a sum for each column."
SOURCES = [DIMENSIONS, PRESERVE, COLUMNS, ROWS]


def fixture():
    return {"kind": "matrix", "anchor": ANCHOR, "question": "What changes shape?", "input": "A",
            "rows": 12, "columns": 3, "evidence": SOURCES[:3],
            "operations": [{"mode": "preserve", "label": "A + 2", "evidence": PRESERVE},
                           {"mode": "collapse_columns", "label": "A.sum(axis=1)", "evidence": COLUMNS}]}


def test_grounded_shape_and_operations_persist_and_pass_generation_gate():
    figure = fixture()
    assert checked_visuals([figure], ANCHOR, SOURCES) == [figure]
    assert _checked_candidates([figure], ANCHOR, SOURCES) == [figure]
    assert 'matrix' in DISCOVERY_GUIDANCE and 'collapse_columns' in _focused_guidance('matrix')


def test_column_and_row_aggregation_are_distinct():
    figure = fixture()
    figure["operations"][0] = {"mode":"collapse_rows", "label":"A.sum(axis=0)", "evidence":ROWS}
    figure["evidence"] = [DIMENSIONS, ROWS, COLUMNS]
    assert checked_visuals([figure], ANCHOR, SOURCES) == [figure]


@pytest.mark.parametrize("mutate", [
    lambda f: f.update(rows=13),
    lambda f: f.update(rows=3, columns=12),
    lambda f: f.update(rows=True),
    lambda f: f.update(columns=100001),
    lambda f: f.update(input="B"),
    lambda f: f["operations"][1].update(mode="collapse_rows"),
    lambda f: f["operations"][1].update(label="A.mean(axis=1)"),
    lambda f: f["operations"][1].update(values=[1,2]),
    lambda f: f["operations"][0].update(mode="collapse_columns"),
    lambda f: f.update(evidence=[DIMENSIONS,PRESERVE]),
    lambda f: f["operations"].pop(),
])
def test_rejects_invented_dimension_operation_or_values(mutate):
    figure = fixture()
    mutate(figure)
    assert not checked_visuals([figure], ANCHOR, SOURCES)


@pytest.mark.parametrize("quote", ["A.sort(axis=1) sorts each row.", "A.sum(axis=1,keepdims=True) adds each row."])
def test_axis_does_not_imply_reduced_shape(quote):
    figure = fixture()
    figure["operations"][1].update(label=quote.split(' ')[0], evidence=quote)
    figure["evidence"][2] = quote
    assert not checked_visuals([figure], ANCHOR, [DIMENSIONS,PRESERVE,quote])


def test_note_recovery_uses_actual_code_not_an_axis_definition():
    markdown = "**Sample.** `board` has dimensions 8×6.\n\n```python\ntotals = board.sum(axis=1)\n```\n\n`board + 3` changes each cell.\n\nAxis 0 signifies rows; axis 1 signifies columns."
    candidate = matrix_note_candidate(markdown, note_evidence_passages(markdown))
    assert candidate and [(op['mode'],op['label']) for op in candidate['operations']] == [
        ('preserve','board + 3'), ('collapse_columns','board.sum(axis=1)')]
    assert _checked_candidates([candidate], markdown, [])
    for non_example in (markdown.replace('board.sum(axis=1)', 'board.sort(axis=1)'),
                        markdown.replace('board.sum(axis=1)', 'other.sum(axis=1)'),
                        markdown.replace('board + 3', 'other + 3')):
        assert matrix_note_candidate(non_example, note_evidence_passages(non_example)) is None
