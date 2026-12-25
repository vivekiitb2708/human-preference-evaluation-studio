class Problem(Exception):
    """An error that is safe and useful to show to the person."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status
