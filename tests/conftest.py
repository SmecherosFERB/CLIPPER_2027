import os
import tempfile

# test data stays apart from the real one; must be set before the first import
os.environ["CLIPPER_DATA"] = tempfile.mkdtemp(prefix="clipper-test-")
os.environ.pop("CLIPPER_PASSWORD", None)
os.environ.pop("ANTHROPIC_API_KEY", None)

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _own_temp(tmp_path_factory):
    tmp_path_factory.getbasetemp()  # chosen before the app starts, which moves and empties its temporary folder


@pytest.fixture(scope="session", autouse=True)
def _ffmpeg():
    """As at app startup: also finds a full ffmpeg that is not in PATH (Homebrew)."""
    from clipper import media
    media.require_ffmpeg()
