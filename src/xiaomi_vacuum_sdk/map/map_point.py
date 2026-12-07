"""A position on the map."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MapPoint:
    """
    A position in device (millimeter) coordinates, with an optional heading in degrees.

    ``travel`` marks a path point the vacuum recorded while driving without
    cleaning (to a room, back to the dock); the renderer leaves it out.
    """

    x: float
    y: float
    angle: float | None = None
    travel: bool = False
