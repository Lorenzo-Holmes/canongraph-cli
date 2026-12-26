class CanonGraphError(Exception):
    """Base error for expected CanonGraph failures."""


class ProjectLoadError(CanonGraphError):
    """Raised when authoring files cannot be loaded."""


class CompilationError(CanonGraphError):
    """Raised when a build cannot be produced."""
