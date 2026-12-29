"""Shared RGB mapping for signed displacement contours and their legends."""


def div_color(f):
    """Map U / vmax to a blue-white-red scale, saturating outside [-1, 1]."""
    endpoint = (33, 102, 172) if f < 0 else (178, 24, 43)
    intensity = min(abs(f), 1.0)
    return tuple(round(247 + (channel - 247) * intensity) for channel in endpoint)
