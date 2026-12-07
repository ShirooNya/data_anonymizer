import pytest

from src.engine.patterns import DEFAULT_RULES
from src.engine.regex_safety import MAX_PATTERN_LENGTH, UnsafeRegexError, compile_safe_regex


@pytest.mark.parametrize("rule", DEFAULT_RULES, ids=lambda r: r.name)
def test_default_rules_are_safe(rule):
    compiled = compile_safe_regex(rule.pattern.pattern)
    assert compiled.pattern == rule.pattern.pattern


@pytest.mark.parametrize(
    "pattern",
    [
        r"\+?\d[\d\s\-\(\)]{8,}\d",
        r"\d{4}\s?\d{6}",
        r"(?:\d{1,3}\.){3}\d{1,3}",
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        r"sk-[A-Za-z0-9]{20,}",
        r"(?:foo|bar)+",
        r"[a-z]+[0-9]+",
    ],
)
def test_safe_custom_patterns_allowed(pattern: str):
    assert compile_safe_regex(pattern) is not None


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "[unclosed",
        "a" * (MAX_PATTERN_LENGTH + 1),
        r".*",
        r"a*",
        r"^$",
        r"(a+)+$",
        r"(a*)*$",
        r"(\d+\s?)+",
        r"(a?){25}a{25}",
        r"((a+){4}){4}",
        r"(a|a)+",
        r"(a|ab)+",
        r"(foo|foobar)+",
        r"(\wa|\da)+",
        r"(foo|)+",
        r"(?i)(ab|AB)+",
        r".*.*=",
        r"a+a+b",
        r"\w+\d+",
        r"(foo)\1",
        r"a{1,200}",
        "(" * 16 + "a" + ")" * 16,
        r"((?=.*a)b)+",
    ],
)
def test_unsafe_or_invalid_patterns_rejected(pattern: str):
    with pytest.raises(UnsafeRegexError):
        compile_safe_regex(pattern)
