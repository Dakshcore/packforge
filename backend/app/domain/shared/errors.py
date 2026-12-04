"""The exception the domain ports raise where the TS code does `throw new Error(message)`.

The API turns such errors into HTTP errors with the same message: its
`invalid(...)` helper gives 422 and `transition(...)` gives 409 (prompt 6). One
Python class for all of them makes that mapping simple, and `str(error)` is
exactly the TS message.
"""


class DomainError(Exception):
    """A plain JavaScript `Error` thrown by code in packages/*."""
