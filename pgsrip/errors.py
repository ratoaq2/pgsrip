class PgsripError(Exception):
    """The base of the errors of pgsrip."""


class CorruptDataError(PgsripError):
    """The data of a track has no subtitle that pgsrip can read."""
