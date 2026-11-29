"""Layer 2: the engine that owns what the model may do.

The brain (Layer 1) turns speech into one proposed tool call. This package decides whether that
call is allowed right now, parks it as a read-back when it touches money or stock, and runs it —
exactly once — when the owner says yes. Domain writes stay in app/services.
"""

from app.engine.engine import Engine, EngineBlocked  # noqa: F401
from app.engine import modes, proposals  # noqa: F401
