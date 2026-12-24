import pytest

from app.analysis.model_drawing import checked_svg


def svg(body, extra=""):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 160" {extra}>{body}</svg>'


def test_preserves_model_geometry_text_and_transform_exactly():
    drawing = svg(
        '<title>链表插入</title><g fill="none" transform="translate(10 20)">'
        '<rect x="10" y="15" width="80" height="35" rx="4" stroke="#334155"/>'
        '<path d="M 90 30 L 140 30 l -8 -5 m 8 5 l -8 5" stroke="black" stroke-linecap="round"/>'
        '<polygon points="150,25 160,30 150,35" fill="#123"/>'
        '<text x="50" y="36" text-anchor="middle" font-size="12" fill="#111">A &amp; B<tspan dx="4">节点</tspan></text>'
        '</g>',
        'width="320px" height="160"',
    )
    assert checked_svg(drawing) == drawing


@pytest.mark.parametrize("body", [
    '<script>alert(1)</script>',
    '<foreignObject width="10" height="10"><div/></foreignObject>',
    '<image href="https://example.org/x.png"/>',
    '<a href="https://example.org/"><text>link</text></a>',
    '<use href="#item"/>',
    '<animate attributeName="x" from="0" to="10"/>',
    '<style>rect { fill: url(https://example.org/p) }</style>',
    '<defs><linearGradient/></defs>',
    '<rect width="10" height="10" onload="alert(1)"/>',
    '<rect width="10" height="10" style="fill:red"/>',
    '<rect width="10" height="10" fill="url(https://example.org/a)"/>',
    '<rect width="10" height="10" fill="u&#114;l(#a)"/>',
    '<rect width="10" height="10" fill="var(--a)"/>',
    '<rect width="10" height="10" stroke="data:image/svg+xml,abc"/>',
    '<rect width="10" height="10" xmlns:xlink="http://www.w3.org/1999/xlink"/>',
    '<rect xmlns="" width="10" height="10"/>',
    '<text xml:base="https://example.org/">hello</text>',
    '<g transform="url(https://example.org/x)"/>',
    '<g transform="translate(1) rotate(20) scale(1e9)"/>',
    '<text font-family="url(https://example.org/font)">hello</text>',
    '<path d="M0 0 L1e999 1"/>',
    '<rect width="10" height="10" opacity="2"/>',
    '<svg viewBox="0 0 10 10"><circle r="3"/></svg>',
    '<g>unwrapped text</g>',
    '<rect width="4" height="6"><text>not valid here</text></rect>',
    '<g><![CDATA[hello]]></g>',
    '<!-- comment --><circle r="3"/>',
    '<?xml-stylesheet href="https://example.org/x"?><circle r="3"/>',
])
def test_rejects_non_static_or_out_of_contract_svg(body):
    assert checked_svg(svg(body)) is None


@pytest.mark.parametrize("drawing", [
    '<?xml version="1.0"?>' + svg('<circle r="3"/>'),
    '<!DOCTYPE svg [<!ENTITY a SYSTEM "https://example.org/x">]>' + svg('<text>&a;</text>'),
    '<svg viewBox="0 0 320 160"><circle r="3"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg"><circle r="3"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 -10 10"><circle r="3"/></svg>',
    svg('<circle r="3"/>', 'width="9999"'),
    svg('<g>' * 13 + '<circle r="3"/>' + '</g>' * 13),
    svg('<circle r="3"/>' * 161),
    svg('<text>' + 'a' * 40_000 + '</text>'),
    svg('<polyline points="' + '1,2 ' * 2001 + '"/>'),
    svg('<circle r="3"/>') + '<html/>',
    None,
    {},
])
def test_rejects_invalid_document_or_complexity(drawing):
    assert checked_svg(drawing) is None


def test_accepts_explicit_svg_prefix_and_typical_geometry():
    drawing = '<s:svg xmlns:s="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><s:ellipse cx="50" cy="20" rx="4" ry="8"/><s:line x1="0" y1="10" x2="80" y2="10" stroke="black" stroke-dasharray="4,2"/></s:svg>'
    assert checked_svg(drawing) == drawing


@pytest.mark.parametrize("body", [
    '', '<g/>', '<title>title</title><desc>description</desc>',
    '<text x="10" y="20">text only<tspan>label</tspan></text>',
    '<rect x="4" y="2"/>', '<rect width="0" height="5"/>',
    '<circle/>', '<ellipse rx="0" ry="10"/>', '<line x1="2" x2="2" y1="3" y2="3"/>',
    '<polyline points="1,2 1,2"/>', '<polygon points="1,2 1,2 1,3"/>',
    '<path d="M0 0 M5 5"/>', '<path d="M0 0 Z"/>', '<path d="M0 0 L"/>',
])
def test_requires_a_drawing_primitive_with_geometry(body):
    assert checked_svg(svg(body)) is None


@pytest.mark.parametrize("body", [
    '<rect width="40px" height="20px"/>', '<circle r="6"/>',
    '<ellipse rx="5" ry="6"/>', '<line x2="20"/>',
    '<polygon points="0,0 5,9 10,0"/>', '<polyline points="0,0 10,5"/>',
    '<path d="M0 0 L5 10"/>', '<path d="M0 0 5 10"/>',
    '<g><text x="2" y="5">label</text><circle r="3"/></g>',
])
def test_shape_with_required_geometry_is_enough(body):
    drawing = svg(body)
    assert checked_svg(drawing) == drawing
