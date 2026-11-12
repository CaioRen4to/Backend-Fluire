class ConsultorError(Exception):
    """Public, sanitized error from the bounded assistant workflow."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status
