class QuizNotFoundError(Exception):
    """The quiz or its part does not exist, or it is of another person."""


class QuizTopicNotFoundError(Exception):
    """The person has no result about this topic in the workspace."""


class InvalidAnswerError(Exception):
    """The answer does not fit the type of the question. The message tells what to send."""


class AnswerNotExpectedError(Exception):
    """The question is answered already, or the flashcard is not due yet."""


class AttemptNotRateableError(Exception):
    """Only an open flashcard gets a rating, and only once."""


class QuizInWorkError(Exception):
    """The worker still writes the quiz, so its use is neither final nor returned."""


class QuizKeptByOrganizationError(Exception):
    pass


class MalformedQuizError(Exception):
    """The model broke a rule. The message is a code without the text of the question."""
