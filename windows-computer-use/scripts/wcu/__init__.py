"""Windows computer use for any vision-capable model."""
from . import win

win.set_dpi_aware()  # must happen before any coordinate is read

__version__ = "0.1.0"
