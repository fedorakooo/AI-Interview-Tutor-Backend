class TemplateNotFoundError(Exception):
    """The template does not exist, or the person may not see it. The answer never tells which."""


class TemplateVersionNotFoundError(Exception):
    pass


class TemplateDraftNotFoundError(Exception):
    """Everything in the template is already published."""


class DraftNotReviewedError(Exception):
    """The draft comes from a model, and nobody has saved it after a check."""


class TemplateArchivedError(Exception):
    pass


class TemplateChoiceRequiredError(Exception):
    """A catalogue template serves every level and language, so the person must choose them."""


class TemplateChoiceFixedError(Exception):
    """The version of an organization sets the level and the language."""


class EmptyDraftError(Exception):
    """The text gives no topic for an interview."""


class DraftUnavailableError(Exception):
    """The model did not give a usable answer in time. A repeat can help."""
