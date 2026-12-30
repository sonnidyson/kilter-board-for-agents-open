"""Kilter Board for Agents: light climbs on a Kilter Board, keep a log, and read the moves from a phone video."""

__version__ = "0.1.0"


class KilterError(Exception):
    """A problem the person at the board can do something about. The message says what."""
