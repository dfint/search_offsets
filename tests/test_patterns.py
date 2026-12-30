from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from search_offsets.patterns import convert_to_pattern, hex_to_bytes, load_patterns
from search_offsets.render_template import init_jinja_env

REPO_ROOT = Path(__file__).parent.parent


@given(st.integers(0, 255))
def test_hex_to_bytes(byte: int) -> None:
    assert hex_to_bytes(f"{byte:02X}") == byte.to_bytes(1, "little")


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (["??"], [None]),
        (["FF"], [255]),
        (["FF", "??"], [255, None]),
    ],
)
def test_convert_to_pattern(pattern: list[str], expected: list[int | None]) -> None:
    assert convert_to_pattern(pattern) == expected


@pytest.mark.parametrize(
    "patterns_file",
    ["fn_byte_patterns.ffsess", "fn_byte_patterns_elf.ffsess"],
)
def test_patterns_include_add_string(patterns_file: str) -> None:
    patterns = load_patterns(REPO_ROOT / patterns_file)
    names = [p.name for p in patterns]
    assert "add_string" in names


def test_templates_render_add_string() -> None:
    env = init_jinja_env()
    linux_rendered = env.get_template("linux_offsets.toml.jinja").render(
        add_string=0x6A2CC0,
        checksum=0x1234,
        version_name="53.18 other linux64",
    )
    assert "add_string = 0x6A2CC0" in linux_rendered

    windows_rendered = env.get_template("windows_offsets.toml.jinja").render(
        string_copy_n=0x1,
        string_append_n=0x2,
        std_string_ctor=0x3,
        addst=0x4,
        addst_top=0x5,
        addst_flag=0x6,
        add_string=0xBCCB0,
        standardstringentry=0x7,
        lower_case_string=0x8,
        upper_case_string=0x9,
        lower_case_string_1=0xA,
        capitalize_string_words=0xB,
        capitalize_string_first_word=0xC,
        checksum=0x1234,
        version_name="53.18 other win64",
    )
    assert "add_string = 0xBCCB0" in windows_rendered
