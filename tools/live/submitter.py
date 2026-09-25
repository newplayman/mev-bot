"""Abstract transaction submitter interface for trading infrastructure."""

from abc import ABC, abstractmethod


class Submitter(ABC):
    """Abstract transaction submitter/broadcaster. NO concrete
    implementation exists in this repository as of this task -- see
    Signer's docstring for the same reasoning. Defines the interface future
    live-trading code will depend on; tests use a fake subclass."""

    @abstractmethod
    def submit(self, signed_tx: bytes) -> str:
        """Broadcasts a signed transaction and returns its tx hash. Never
        implemented in this repo yet."""
        raise NotImplementedError

    @abstractmethod
    def get_transaction_status(self, tx_hash: str) -> str:
        """Returns a status string, e.g. 'pending'/'confirmed'/'failed'/'unknown'."""
        raise NotImplementedError
