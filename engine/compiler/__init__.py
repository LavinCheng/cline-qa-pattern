"""Batch QA compiler. Rule intent, coverage and geometry are separate contracts."""


class CompileError(ValueError):
    """Expected per-rule failure. Codes, never raw PDK text, may cross the plugin boundary."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)
