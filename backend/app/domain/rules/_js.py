"""JavaScript string behaviour the rule packs depend on (not in app/domain/shared/js.py yet).

JavaScript      Python               why not the obvious Python
s.trim()        js_trim(s)           str.strip() also removes 0x1C-0x1F and 0x85 (NEL),
                                     but keeps 0xFEFF (BOM); JavaScript does the opposite
/\\d/            re "[0-9]"           Python's \\d also matches Devanagari, Arabic-Indic,
                                     fullwidth, ... digits; JavaScript's \\d is 0-9 only
"""

# What String.prototype.trim() removes: ECMAScript WhiteSpace and LineTerminator,
# as code points. Checked against Node for every UTF-16 code unit
# (tests/fixtures/rules_legal_metrology.json, "jsTrimRemoves").
_JS_WHITESPACE_CODE_POINTS = (
    0x09, 0x0A, 0x0B, 0x0C, 0x0D,  # tab, line feed, vertical tab, form feed, carriage return
    0x20, 0xA0, 0x1680,  # space, no-break space, Ogham space mark
    *range(0x2000, 0x200B),  # en quad ... hair space
    0x2028, 0x2029,  # line separator, paragraph separator
    0x202F, 0x205F, 0x3000,  # narrow no-break, medium mathematical, ideographic space
    0xFEFF,  # byte order mark (zero width no-break space)
)  # fmt: skip
JS_WHITESPACE = "".join(map(chr, _JS_WHITESPACE_CODE_POINTS))


def js_trim(text: str) -> str:
    """JavaScript's string.trim()."""
    return text.strip(JS_WHITESPACE)
