"""The refusal ``agac tune`` raises: a sentence that says what to do."""


class TuneError(Exception):
    """A tuning that cannot start or finish; its message names the fix."""
