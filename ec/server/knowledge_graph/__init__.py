"""Unified knowledge management: document sources and editable extraction drafts."""
from pathlib import Path
import sys
# Reviewed offline additions, without replacing the host's existing libraries.
_deps=str(Path(__file__).parent/'_deps')
if _deps not in sys.path:sys.path.append(_deps)
