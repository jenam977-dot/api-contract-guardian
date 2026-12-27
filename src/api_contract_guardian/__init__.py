"""API Contract Guardian — direction-aware OpenAPI breaking-change diff."""

__version__ = "0.1.0"

from .diff import Finding, Report, diff_specs  # noqa: E402,F401
from .loader import SpecError, load_spec  # noqa: E402,F401
