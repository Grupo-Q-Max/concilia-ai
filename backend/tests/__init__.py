"""Use a disposable SQLite database before importing the application in tests."""

import os
from tempfile import TemporaryDirectory

_data_directory = TemporaryDirectory(prefix="concilia-tests-", ignore_cleanup_errors=True)
os.environ["CONCILIA_DATA_DIR"] = _data_directory.name
os.environ["ENVIRONMENT"] = "test"
os.environ["DB_TYPE"] = "sqlite"
os.environ["SECRET_KEY"] = ""
os.environ["CONCILIA_SECRET_KEY"] = ""
os.environ["WEBSITE_SITE_NAME"] = ""
