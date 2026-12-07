import re
import re._parser as sre_parse
from dataclasses import dataclass
from typing import Any

MAX_PATTERN_LENGTH = 500
MAX_REPEAT_BOUND = 100
MAX_NESTING_DEPTH = 15
MAX_VARIABLE_OUTER_REPEAT = 5
MAX_FIXED_OUTER_REPEAT = 10

_REPEAT_OPS = frozenset({
    sre_parse.MAX_REPEAT,
    sre_parse.MIN_REPEAT,
    sre_parse.POSSESSIVE_REPEAT,
})
_GROUPREF_OPS = frozenset({
    sre_parse.GROUPREF,
    sre_parse.GROUPREF_EXISTS,
})
_LOOKAROUND_OPS = frozenset({
    sre_parse.ASSERT,
    sre_parse.ASSERT_NOT,
})
_DIGIT_CATS = frozenset({sre_parse.CATEGORY_DIGIT, sre_parse.CATEGORY_UNI_DIGIT})
_SPACE_CATS = frozenset({sre_parse.CATEGORY_SPACE, sre_parse.CATEGORY_UNI_SPACE})
_WORD_CATS = frozenset({
    sre_parse.CATEGORY_WORD,
    sre_parse.CATEGORY_LOC_WORD,
    sre_parse.CATEGORY_UNI_WORD,
})
_ASCII_SPACE_RANGES = ((9, 13), (32, 32))
_ASCII_WORD_RANGES = ((48, 57), (65, 90), (95, 95), (97, 122))
_EXACT_RANGE_SCAN_LIMIT = 256


class UnsafeRegexError(ValueError):
    pass


@dataclass(frozen=True)
class _CharSet:
    universe: bool = False
    ranges: tuple[tuple[int, int], ...] = ()
    digit: bool = False
    word: bool = False
    space: bool = False

    def is_empty(self) -> bool:
        return not (self.universe or self.ranges or self.digit or self.word or self.space)

    def union(self, other: "_CharSet") -> "_CharSet":
        if self.universe or other.universe:
            return _UNIVERSE
        return _CharSet(
            ranges=self.ranges + other.ranges,
            digit=self.digit or other.digit,
            word=self.word or other.word,
            space=self.space or other.space,
        )

    def overlaps(self, other: "_CharSet") -> bool:
        if self.is_empty() or other.is_empty():
            return False
        if self.universe or other.universe:
            return True
        if (self.digit and (other.digit or other.word)) or (other.digit and self.word):
            return True
        if self.word and other.word:
            return True
        if self.space and other.space:
            return True
        for lo1, hi1 in self.ranges:
            for lo2, hi2 in other.ranges:
                if lo1 <= hi2 and lo2 <= hi1:
                    return True
            if other.digit and _range_has_digit(lo1, hi1):
                return True
            if other.word and _range_has_word(lo1, hi1):
                return True
            if other.space and _range_has_space(lo1, hi1):
                return True
        for lo2, hi2 in other.ranges:
            if self.digit and _range_has_digit(lo2, hi2):
                return True
            if self.word and _range_has_word(lo2, hi2):
                return True
            if self.space and _range_has_space(lo2, hi2):
                return True
        return False


_EMPTY = _CharSet()
_UNIVERSE = _CharSet(universe=True)


def _range_intersects(lo: int, hi: int, targets: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= t_hi and t_lo <= hi for t_lo, t_hi in targets)


def _range_has_digit(lo: int, hi: int) -> bool:
    if _range_intersects(lo, hi, ((48, 57),)):
        return True
    if hi < 128:
        return False
    if hi - lo > _EXACT_RANGE_SCAN_LIMIT:
        return True
    return any(chr(cp).isdigit() for cp in range(lo, hi + 1))


def _range_has_word(lo: int, hi: int) -> bool:
    if _range_intersects(lo, hi, _ASCII_WORD_RANGES):
        return True
    if hi < 128:
        return False
    if hi - lo > _EXACT_RANGE_SCAN_LIMIT:
        return True
    return any(cp == 95 or chr(cp).isalnum() for cp in range(lo, hi + 1))


def _range_has_space(lo: int, hi: int) -> bool:
    if _range_intersects(lo, hi, _ASCII_SPACE_RANGES):
        return True
    if hi < 128:
        return False
    if hi - lo > _EXACT_RANGE_SCAN_LIMIT:
        return True
    return any(chr(cp).isspace() for cp in range(lo, hi + 1))


def _literal_charset(cp: int, ignore_case: bool) -> _CharSet:
    if not ignore_case:
        return _CharSet(ranges=((cp, cp),))
    ch = chr(cp)
    variants = {cp}
    lo, hi = ch.lower(), ch.upper()
    if len(lo) == 1:
        variants.add(ord(lo))
    if len(hi) == 1:
        variants.add(ord(hi))
    return _CharSet(ranges=tuple((v, v) for v in sorted(variants)))


def _category_charset(cat: Any) -> _CharSet:
    if cat in _DIGIT_CATS:
        return _CharSet(digit=True)
    if cat in _WORD_CATS:
        return _CharSet(word=True)
    if cat in _SPACE_CATS:
        return _CharSet(space=True)
    return _UNIVERSE


def _in_charset(items: list[tuple[Any, Any]], ignore_case: bool) -> _CharSet:
    if items and items[0][0] == sre_parse.NEGATE:
        return _UNIVERSE
    acc = _EMPTY
    for op, av in items:
        if op == sre_parse.LITERAL:
            acc = acc.union(_literal_charset(av, ignore_case))
        elif op == sre_parse.RANGE:
            lo, hi = av
            if ignore_case and hi < 128:
                extra: list[tuple[int, int]] = [(lo, hi)]
                if lo <= 90 and hi >= 65:
                    extra.append((max(lo, 65) + 32, min(hi, 90) + 32))
                if lo <= 122 and hi >= 97:
                    extra.append((max(lo, 97) - 32, min(hi, 122) - 32))
                acc = acc.union(_CharSet(ranges=tuple(extra)))
            elif ignore_case:
                return _UNIVERSE
            else:
                acc = acc.union(_CharSet(ranges=((lo, hi),)))
        elif op == sre_parse.CATEGORY:
            acc = acc.union(_category_charset(av))
        else:
            return _UNIVERSE
    return acc


def _is_nullable(seq: Any) -> bool:
    for op, av in seq:
        if op in _REPEAT_OPS:
            min_count, _, body = av
            if min_count > 0 and not _is_nullable(body):
                return False
        elif op == sre_parse.SUBPATTERN:
            if not _is_nullable(av[3]):
                return False
        elif op == sre_parse.ATOMIC_GROUP:
            if not _is_nullable(av):
                return False
        elif op == sre_parse.BRANCH:
            if not any(_is_nullable(branch) for branch in av[1]):
                return False
        elif op in (sre_parse.AT, sre_parse.ASSERT, sre_parse.ASSERT_NOT):
            continue
        else:
            return False
    return True


def _boundary_chars(seq: Any, ignore_case: bool, *, reverse: bool = False) -> _CharSet:
    items = list(reversed(seq)) if reverse else list(seq)
    acc = _EMPTY
    for op, av in items:
        if op == sre_parse.LITERAL:
            return acc.union(_literal_charset(av, ignore_case))
        if op == sre_parse.IN:
            return acc.union(_in_charset(av, ignore_case))
        if op == sre_parse.CATEGORY:
            return acc.union(_category_charset(av))
        if op in (sre_parse.ANY, sre_parse.NOT_LITERAL):
            return _UNIVERSE
        if op in _REPEAT_OPS:
            min_count, _, body = av
            acc = acc.union(_boundary_chars(body, ignore_case, reverse=reverse))
            if min_count > 0 and not _is_nullable(body):
                return acc
        elif op == sre_parse.SUBPATTERN:
            _, add_flags, del_flags, body = av
            sub_ic = (ignore_case or bool(add_flags & re.IGNORECASE)) and not bool(
                del_flags & re.IGNORECASE
            )
            acc = acc.union(_boundary_chars(body, sub_ic, reverse=reverse))
            if not _is_nullable(body):
                return acc
        elif op == sre_parse.ATOMIC_GROUP:
            acc = acc.union(_boundary_chars(av, ignore_case, reverse=reverse))
            if not _is_nullable(av):
                return acc
        elif op == sre_parse.BRANCH:
            branches = av[1]
            for branch in branches:
                acc = acc.union(_boundary_chars(branch, ignore_case, reverse=reverse))
            if not any(_is_nullable(branch) for branch in branches):
                return acc
        elif op in (sre_parse.AT, sre_parse.ASSERT, sre_parse.ASSERT_NOT):
            continue
        else:
            return _UNIVERSE
    return acc


def _contains_unbounded_repeat(seq: Any) -> bool:
    for op, av in seq:
        if op in _REPEAT_OPS:
            _, max_count, body = av
            if max_count == sre_parse.MAXREPEAT or _contains_unbounded_repeat(body):
                return True
        elif op == sre_parse.SUBPATTERN:
            if _contains_unbounded_repeat(av[3]):
                return True
        elif op == sre_parse.ATOMIC_GROUP:
            if _contains_unbounded_repeat(av):
                return True
        elif op == sre_parse.BRANCH:
            if any(_contains_unbounded_repeat(b) for b in av[1]):
                return True
        elif op in _LOOKAROUND_OPS:
            if _contains_unbounded_repeat(av[1]):
                return True
    return False


def _validate_ast(
    seq: Any,
    *,
    depth: int,
    repeat_factor: int | None,
    has_variable_ancestor: bool,
    ignore_case: bool,
) -> None:
    if depth > MAX_NESTING_DEPTH:
        raise UnsafeRegexError(
            f"Regular expression nesting depth exceeds limit ({MAX_NESTING_DEPTH})"
        )

    prev_unbounded_last: _CharSet | None = None

    for op, av in seq:
        if op in _GROUPREF_OPS:
            raise UnsafeRegexError("Backreferences are not allowed due to ReDoS risk")

        if op in _REPEAT_OPS:
            min_count, max_count, body = av
            is_unbounded = max_count == sre_parse.MAXREPEAT
            is_variable = is_unbounded or max_count > min_count

            if not is_unbounded and max_count > MAX_REPEAT_BOUND:
                raise UnsafeRegexError(
                    f"Repeat upper bound ({max_count}) exceeds limit ({MAX_REPEAT_BOUND})"
                )

            in_dangerous_outer = (
                repeat_factor is None
                or repeat_factor > MAX_FIXED_OUTER_REPEAT
                or (has_variable_ancestor and repeat_factor > MAX_VARIABLE_OUTER_REPEAT)
            )
            if is_variable and in_dangerous_outer:
                raise UnsafeRegexError(
                    "Nested quantifiers are rejected to prevent catastrophic backtracking (ReDoS)"
                )

            if is_unbounded:
                curr_first = _boundary_chars(body, ignore_case, reverse=False)
                if prev_unbounded_last is not None and prev_unbounded_last.overlaps(curr_first):
                    raise UnsafeRegexError(
                        "Adjacent overlapping unbounded quantifiers can cause ReDoS"
                    )
                prev_unbounded_last = _boundary_chars(body, ignore_case, reverse=True)
            else:
                prev_unbounded_last = None

            next_factor = (
                None
                if (repeat_factor is None or is_unbounded)
                else repeat_factor * max(max_count, 1)
            )
            _validate_ast(
                body,
                depth=depth + 1,
                repeat_factor=next_factor,
                has_variable_ancestor=has_variable_ancestor or is_variable,
                ignore_case=ignore_case,
            )
            continue

        prev_unbounded_last = None

        if op == sre_parse.SUBPATTERN:
            _, add_flags, del_flags, body = av
            sub_ic = (ignore_case or bool(add_flags & re.IGNORECASE)) and not bool(
                del_flags & re.IGNORECASE
            )
            _validate_ast(
                body,
                depth=depth + 1,
                repeat_factor=repeat_factor,
                has_variable_ancestor=has_variable_ancestor,
                ignore_case=sub_ic,
            )
        elif op == sre_parse.ATOMIC_GROUP:
            _validate_ast(
                av,
                depth=depth + 1,
                repeat_factor=repeat_factor,
                has_variable_ancestor=has_variable_ancestor,
                ignore_case=ignore_case,
            )
        elif op == sre_parse.BRANCH:
            branches = av[1]
            in_risky_repeat = (
                repeat_factor is None or repeat_factor > MAX_VARIABLE_OUTER_REPEAT
            )
            if in_risky_repeat:
                first_sets: list[_CharSet] = []
                for branch in branches:
                    if _is_nullable(branch):
                        raise UnsafeRegexError(
                            "Quantified alternation contains an empty-matching branch (ReDoS risk)"
                        )
                    fs = _boundary_chars(branch, ignore_case, reverse=False)
                    if any(fs.overlaps(existing) for existing in first_sets):
                        raise UnsafeRegexError(
                            "Quantified alternation has overlapping branches (ReDoS risk)"
                        )
                    first_sets.append(fs)
            for branch in branches:
                _validate_ast(
                    branch,
                    depth=depth + 1,
                    repeat_factor=repeat_factor,
                    has_variable_ancestor=has_variable_ancestor,
                    ignore_case=ignore_case,
                )
        elif op in _LOOKAROUND_OPS:
            body = av[1]
            if (repeat_factor is None or repeat_factor > 1) and _contains_unbounded_repeat(body):
                raise UnsafeRegexError(
                    "Lookaround with unbounded quantifier inside a repeated group is not allowed"
                )
            _validate_ast(
                body,
                depth=depth + 1,
                repeat_factor=repeat_factor,
                has_variable_ancestor=has_variable_ancestor,
                ignore_case=ignore_case,
            )


def compile_safe_regex(pattern: str) -> re.Pattern[str]:
    if not pattern:
        raise UnsafeRegexError("Regular expression must not be empty")
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise UnsafeRegexError(
            f"Regular expression length exceeds limit ({MAX_PATTERN_LENGTH} chars)"
        )

    try:
        parsed = sre_parse.parse(pattern)
    except re.error as exc:
        raise UnsafeRegexError(f"Invalid regular expression: {exc}") from exc

    _validate_ast(
        parsed,
        depth=1,
        repeat_factor=1,
        has_variable_ancestor=False,
        ignore_case=bool(parsed.state.flags & re.IGNORECASE),
    )

    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise UnsafeRegexError(f"Invalid regular expression: {exc}") from exc

    # Защита от бесконечной/посимвольной замены пустых совпадений вроде `a*` или `.*`
    if compiled.search("") is not None:
        raise UnsafeRegexError("Regular expression must not match an empty string")

    return compiled
