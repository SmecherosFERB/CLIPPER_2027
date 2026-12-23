import os
import tempfile

# datele testelor stau separat de cele reale; trebuie setat înainte de primul import
os.environ["CLIPPER_DATA"] = tempfile.mkdtemp(prefix="clipper-test-")
os.environ.pop("CLIPPER_PASSWORD", None)
os.environ.pop("ANTHROPIC_API_KEY", None)

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _own_temp(tmp_path_factory):
    tmp_path_factory.getbasetemp()  # ales înainte să pornească aplicația, care își mută și își golește folderul temporar
