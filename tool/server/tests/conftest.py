"""The service's tests run without the analyzer: they check the service, not the evaluation (tool/analyzer/tests)."""
import os

os.environ.setdefault("TOOL_ANALYZER", "none")
