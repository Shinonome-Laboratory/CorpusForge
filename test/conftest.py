"""pytest configuration — sets test-specific paths before any imports.

This file is loaded by pytest during collection, before test modules are
imported.  Environment variables here ensure the FastAPI app uses test-only
directories, never touching the production database, uploaded videos, or
temporary files.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Database — isolate from production corpus.db
os.environ["CORPUS_DB_PATH"] = str(PROJECT_ROOT / "../00-data/corpus_test.db")

# Video storage — isolate from production uploadvideo/
os.environ["CORPUS_VIDEO_PATH"] = str(PROJECT_ROOT / "../00-data/uploadvideo_test/")

# Temporary files — isolate from production tmp/
os.environ["CORPUS_TMP_PATH"] = "tmp_test"
