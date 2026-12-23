import pytest

from platform_core.knowledge.dictionary import SkillDictionary, SkillEntry, normalize_name, read_skill_dictionary


@pytest.mark.parametrize("name", ["Postgres", "PostgreSQL", " postgre-SQL ", "PSQL", "ПОСТГРЕС"])
def test_synonyms_are_one_skill(name: str) -> None:
    dictionary = read_skill_dictionary()
    key = dictionary.find_key(name)
    assert (key, dictionary.get_name(key)) == ("postgresql", "PostgreSQL")


def test_similar_names_stay_apart() -> None:
    dictionary = read_skill_dictionary()
    names = ["C", "C++", "C#", "Java", "JavaScript", "SQL", "PostgreSQL", "MySQL", "Indexes of PostgreSQL"]
    assert len({dictionary.find_key(name) for name in names}) == len(names)


def test_unknown_name_ignores_only_case_spaces_and_punctuation() -> None:
    assert normalize_name("  Message   queues: basics! ") == normalize_name("message-queues (basics)")
    assert normalize_name("Учёт") == normalize_name("учет")
    assert normalize_name("?!") == "unnamed"
    assert len(normalize_name("a" * 500)) == 200


def test_name_never_looks_like_a_catalogue_topic() -> None:
    assert "." not in normalize_name("python.testing")


def test_one_synonym_cannot_belong_to_two_skills() -> None:
    entries = [SkillEntry(name="Go", synonyms=["Golang"]), SkillEntry(name="Golang", synonyms=["GoLang 1"])]
    with pytest.raises(ValueError, match="golang"):
        SkillDictionary(entries)
