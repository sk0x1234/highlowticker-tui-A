import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from unittest.mock import AsyncMock, MagicMock
from typing import AsyncIterator


class _MockProvider:
    async def connect(self) -> None: pass
    async def stream(self) -> AsyncIterator[dict]:
        return
        yield  # make it an async generator
    async def disconnect(self) -> None: pass
    def get_metadata(self) -> dict:
        return {"name": "mock", "refresh_rate": 1.0, "is_realtime": False}


def test_highlowtui_accepts_provider():
    from app import HighLowTUI
    provider = _MockProvider()
    app = HighLowTUI(provider=provider)
    assert app._provider is provider
