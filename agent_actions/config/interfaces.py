"""Common interfaces for processors."""

from abc import abstractmethod
from typing import Generic, TypeVar

# Generic type variable for interfaces
T = TypeVar("T")


class ILoader:
    """Base interface for all loaders."""


# Loader interfaces
class IDataLoader(ILoader, Generic[T]):
    """Interface for data loading operations."""

    @abstractmethod
    def load_data(self, file_path: str) -> T:
        """Load data from the given file path."""


class ISourceDataLoader(ILoader):
    """Interface for source data loading operations."""

    @abstractmethod
    def load_source_data(self, source_relative_path: str) -> list[dict]:
        """Load source data from the storage backend."""
