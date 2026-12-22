from shared_models.cv.cv_data import CVData

from platform_core.candidate_profile.documents.snapshot import to_snapshot

CV = {
    "user_name": "Robin Vale",
    "specialization": "Backend developer",
    "skills": [{"name": "Python"}, {"name": "SQL"}],
    "experience": [
        {
            "company": "Northwind",
            "role": "Developer",
            "start_date": "2024-01",
            "responsibilities": ["Call robin@example.com"],
            "technologies": ["PostgreSQL"],
        }
    ],
    "education": [{"institution": "University of Nowhere"}],
}


def test_snapshot_has_only_the_professional_facts() -> None:
    assert to_snapshot(CVData.model_validate(CV)).model_dump() == {
        "specialization": "Backend developer",
        "skills": ["Python", "SQL"],
        "experience": [{"role": "Developer", "company": "Northwind", "technologies": ["PostgreSQL"]}],
    }


def test_empty_cv_gives_an_empty_snapshot() -> None:
    assert to_snapshot(CVData()).model_dump() == {"specialization": None, "skills": [], "experience": []}
