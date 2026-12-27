# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_web_outputs(request, tmp_path_factory, monkeypatch):
    if not request.node.path.is_relative_to(Path(__file__).parent / "tests"):
        return
    outputs = tmp_path_factory.mktemp("isolated-web-outputs")
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(outputs / "operations"))
    for name in ("app", "web.app"):
        module = sys.modules.get(name)
        if module is not None and hasattr(module, "OUTPUTS_DIR"):
            monkeypatch.setattr(module, "OUTPUTS_DIR", outputs)
