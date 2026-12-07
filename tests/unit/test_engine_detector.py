import re

from src.engine.detector import EntityDetector
from src.engine.patterns import EntityType, MaskingRuleConfig, ValidatorType


def test_overlap_resolved_by_higher_priority():
    low = MaskingRuleConfig(
        name="low",
        entity_type=EntityType.CUSTOM,
        pattern=re.compile(r"\d{11}"),
        priority=10,
    )
    high = MaskingRuleConfig(
        name="high",
        entity_type=EntityType.SNILS,
        pattern=re.compile(r"\d{11}"),
        priority=80,
        validator=ValidatorType.SNILS,
    )
    detector = EntityDetector(rules=(low, high))
    entities = detector.detect("11223344595")
    assert len(entities) == 1
    assert entities[0].entity_type == EntityType.SNILS


def test_overlap_tie_prefers_longer_match():
    short = MaskingRuleConfig(
        name="short",
        entity_type=EntityType.CUSTOM,
        pattern=re.compile(r"abc"),
        priority=50,
    )
    long = MaskingRuleConfig(
        name="long",
        entity_type=EntityType.CUSTOM,
        pattern=re.compile(r"abcdef"),
        priority=50,
    )
    detector = EntityDetector(rules=(short, long))
    entities = detector.detect("xx abcdef yy")
    assert len(entities) == 1
    assert entities[0].value == "abcdef"


def test_entity_types_filter():
    detector = EntityDetector()
    text = "artem@gmail.com +7 (999) 123-45-67"
    only_email = detector.detect(text, entity_types={EntityType.EMAIL})
    assert [e.entity_type for e in only_email] == [EntityType.EMAIL]


def test_name_stop_word_trimming_and_rejection():
    detector = EntityDetector()
    assert detector.detect("Привет Иван!") == []

    text = "Уважаемый Иван Петров"
    entities = detector.detect(text)
    assert len(entities) == 1
    assert text[entities[0].start : entities[0].end] == "Иван Петров"


def test_zero_length_matches_skipped_defensively():
    rule = MaskingRuleConfig(
        name="zero",
        entity_type=EntityType.CUSTOM,
        pattern=re.compile(r"a*"),
        priority=10,
    )
    detector = EntityDetector(rules=(rule,))
    entities = detector.detect("bbb")
    assert entities == []
