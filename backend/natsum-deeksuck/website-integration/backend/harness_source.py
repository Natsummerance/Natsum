"""Resolve the matching editable Natsum source; no binary or remote fallback."""
import os
from pathlib import Path


def harness_source_root():
    explicit=os.environ.get('NATSUM_HARNESS_SOURCE_ROOT')
    here=Path(__file__).resolve()
    candidates=[Path(explicit).expanduser()] if explicit else [here.parents[2]/'Natsum',*here.parents]
    for candidate in candidates:
        candidate=candidate.resolve()
        if (candidate/'backend/natsum-core').is_dir():return candidate
    raise FileNotFoundError('Configure NATSUM_HARNESS_SOURCE_ROOT to the matching Natsum source checkout')
