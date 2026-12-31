"""Engineer interactive modification, versioned revisions and personal/team memory store."""


class FeedbackError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
