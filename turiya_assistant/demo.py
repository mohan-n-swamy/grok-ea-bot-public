"""The route over the sample data. The samples can fix the time and the user; everything else is route.run."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import route
from .collect import file_sources, load_setup
from .settings import Settings
from .vault import Vault

SAMPLES = Path(__file__).resolve().parent / "samples"


def run(vault: Vault, samples: Path, settings: Settings) -> route.Result:
    setup = load_setup(samples, settings.owner, datetime.now(settings.zone).replace(tzinfo=None))
    sources = file_sources(lambda name: (samples / name).read_bytes(), settings.off, settings.timeout)
    return route.run(vault, sources, setup, settings, route.open_brain(settings))
