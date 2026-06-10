import pytest

from proscout.memory.memory_manager import MemoryManager


@pytest.fixture
def memory_manager() -> MemoryManager:
    return MemoryManager()

