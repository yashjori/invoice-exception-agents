"""One error type for 'this run cannot finish, and nothing was recorded'."""


class CaseError(RuntimeError):
    """The run stopped with a clear message (missing invoice, failing tool, step cap...). Nothing was written."""
