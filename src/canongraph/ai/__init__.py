"""Optional AI proposal interfaces.

The deterministic compiler never imports a concrete provider from this package.
"""

from .protocol import ExtractionRequest, ExtractionResult, StructuredModelProvider

__all__ = ["ExtractionRequest", "ExtractionResult", "StructuredModelProvider"]
