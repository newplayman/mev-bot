"""Abstract transaction signer interface for trading infrastructure."""

from abc import ABC, abstractmethod


class Signer(ABC):
    """Abstract transaction signer. NO concrete implementation exists in this
    repository as of this task -- real signing requires a separately
    authorized, separately reviewed key-management integration that is
    explicitly out of scope here. This class defines the interface future
    live-trading code will depend on; tests use a fake subclass."""

    @abstractmethod
    def sign_transaction(self, tx: dict) -> bytes:
        """Returns a signed, RLP-encoded raw transaction. Never implemented
        in this repo yet -- see class docstring."""
        raise NotImplementedError

    @abstractmethod
    def address(self) -> str:
        """Returns the checksummed address this signer signs for."""
        raise NotImplementedError
