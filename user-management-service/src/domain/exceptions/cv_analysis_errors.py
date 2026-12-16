class CvAnalysisErasureError(Exception):
    """Platform Core did not confirm the deletion of the CV data."""

    def __init__(self) -> None:
        super().__init__("The CV data could not be deleted")
