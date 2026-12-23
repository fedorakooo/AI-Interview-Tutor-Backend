from shared_models.interview import CvSnapshot, CvSnapshotExperience

from src.domain.value_objects.candidate_cv import CandidateCv
from src.domain.value_objects.cv_experience import CvExperience


class CandidateCvMapper:
    @staticmethod
    def to_snapshot(cv: CandidateCv) -> CvSnapshot:
        return CvSnapshot(
            specialization=cv.specialization,
            skills=list(cv.skills),
            experience=[
                CvSnapshotExperience(role=item.role, company=item.company, technologies=list(item.technologies))
                for item in cv.experience
            ],
        )

    @staticmethod
    def snapshot_to_domain(cv: CvSnapshot) -> CandidateCv:
        return CandidateCv(
            specialization=cv.specialization,
            skills=tuple(cv.skills),
            experience=tuple(
                CvExperience(role=item.role, company=item.company, technologies=tuple(item.technologies))
                for item in cv.experience
            ),
        )
