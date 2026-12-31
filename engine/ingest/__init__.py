"""Controlled Word (DOCX) rule extraction, evidence source maps and IR freeze state machine."""


class DocxError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class IrStoreError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
