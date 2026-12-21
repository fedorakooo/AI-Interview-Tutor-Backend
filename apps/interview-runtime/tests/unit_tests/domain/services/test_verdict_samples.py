import json

from tests.fakes.verdict_samples import PATH, build_samples


def test_the_samples_for_platform_core_hold_the_verdicts_of_this_service() -> None:
    samples = build_samples()

    assert json.loads(PATH.read_text(encoding="utf-8")) == samples
    verdicts = {topic["verdict"] for case in samples["cases"] for topic in case["topics"].values()}
    assert verdicts == {"strong", "adequate", "weak", "not_assessed"}
