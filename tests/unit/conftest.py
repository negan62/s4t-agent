from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fake_lab import Lab, LabApi


@pytest.fixture
async def lab(tmp_path: Path) -> AsyncIterator[Lab]:
    api = LabApi()
    async with api.client() as client:
        yield Lab(tmp_path, api, client)
