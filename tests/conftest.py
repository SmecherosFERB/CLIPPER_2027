import os
import tempfile

# datele testelor stau separat de cele reale; trebuie setat înainte de primul import
os.environ["CLIPPER_DATA"] = tempfile.mkdtemp(prefix="clipper-test-")
os.environ.pop("CLIPPER_PASSWORD", None)
os.environ.pop("ANTHROPIC_API_KEY", None)
