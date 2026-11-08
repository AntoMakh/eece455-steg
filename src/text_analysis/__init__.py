"""Text steganalysis (owner: Karen; branch feature/text-analysis).

Two independent paths:
  * character path -- `inspector` describes code points/spacing, `char_detector` scores them;
  * linguistic path -- `linguistic` scores word choice on a normalised model view.
`encoders` are controlled data generators/extractors for known rules and are
never used by the detectors.
"""

from .analyze import TextAnalysisConfig, analyze_text
from .evidence import TextEvidence, model_view
from .inspector import inspect_text

__all__ = ["analyze_text", "TextAnalysisConfig", "TextEvidence", "model_view", "inspect_text"]
