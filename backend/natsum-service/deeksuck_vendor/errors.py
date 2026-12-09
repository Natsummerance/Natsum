class CoreError(Exception):
    def __init__(self, message, status=400, code="upstream_error", extra=None):
        super().__init__(message)
        self.message, self.status, self.code, self.extra = message, status, code, extra or {}
