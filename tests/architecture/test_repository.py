from checker import REPOSITORY, check_repository, find_components, find_problems, read_exceptions


def test_every_component_is_found_and_has_code() -> None:
    components = {item.directory: len(list(item.files())) for item in find_components(REPOSITORY)}
    assert {
        "apps/interview-runtime",
        "apps/platform-core",
        "libs/contracts",
        "libs/jwt_handler",
        "workers/cv-analysis",
        "workers/notification",
    } <= components.keys()
    assert all(components.values()), components


def test_repository_follows_the_rules_and_has_no_stale_exceptions() -> None:
    problems = find_problems(check_repository(REPOSITORY), read_exceptions())
    assert not problems, "\n" + "\n".join(problems)
