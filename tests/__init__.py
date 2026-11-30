"""Test suite. Run from the repo root: python -m unittest discover -s tests -t . -v"""

import logging
import os
import tempfile
from pathlib import Path

from utils.logger import setup_logging

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

# Send test logging to a throwaway folder so tests never touch logs/app.log or logs/metrics.log.
_app_logger, _ = setup_logging(Path(tempfile.mkdtemp(prefix="ailistener-tests-")))
for _handler in list(_app_logger.handlers):
    if type(_handler) is logging.StreamHandler:
        _app_logger.removeHandler(_handler)
