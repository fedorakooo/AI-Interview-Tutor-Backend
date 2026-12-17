from checker import (
    CORE_DIRECTORY,
    REPOSITORY,
    check_extension,
    check_repository,
    find_components,
    find_problems,
    read_exceptions,
)


def test_every_component_is_found_and_has_code() -> None:
    components = {item.directory: len(list(item.files())) for item in find_components(REPOSITORY)}
    assert {
        "apps/interview-runtime",
        "apps/platform-core",
        "libs/contracts",
        "libs/jwt_handler",
        "workers/ai-processing",
        "workers/cv-analysis",
        "workers/notification",
    } <= components.keys()
    assert all(components.values()), components


def test_repository_follows_the_rules_and_has_no_stale_exceptions() -> None:
    problems = find_problems(check_repository(REPOSITORY), read_exceptions())
    assert not problems, "\n" + "\n".join(problems)


def test_sample_extension_uses_only_the_public_names_of_core() -> None:
    assert check_extension(REPOSITORY / CORE_DIRECTORY / "tests/extensions/sample_extension") == []
