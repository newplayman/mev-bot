"""Pure in-memory provisional feed trigger model; never emits send actions."""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib
from typing import Optional


@dataclass(frozen=True)
class FeedCandidate:
    epoch: int
    block_number: int
    block_hash: Optional[str]
    parent_hash: str
    tx_hash: str
    tx_index: int
    feed_sequence: Optional[int] = None
    payload_digest: Optional[str] = None


@dataclass
class TriggerGate:
    epoch: int
    canonical_parent_hash: str
    active: bool = True
    seen: set[str] = field(default_factory=set)
    orphaned: set[str] = field(default_factory=set)
    pending: dict[tuple[int, int], list[dict]] = field(default_factory=dict)
    finalized_sequences: set[tuple[int, int]] = field(default_factory=set)
    last_finalized_sequence: Optional[int] = None
    revoked: list[dict] = field(default_factory=list)
    confirmed: list[dict] = field(default_factory=list)

    def offer(self, candidate: FeedCandidate) -> Optional[dict]:
        if not self.active or candidate.epoch != self.epoch:
            return None
        parent = candidate.parent_hash.lower()
        if parent != self.canonical_parent_hash.lower():
            return None
        child_hash = candidate.block_hash.lower() if candidate.block_hash else None
        if child_hash and child_hash in self.orphaned:
            return None
        seq = candidate.feed_sequence
        if seq is None and child_hash is not None:
            seq = candidate.block_number  # compatibility for known-child callers
        if seq is None or (child_hash is None and not candidate.payload_digest):
            return None
        if self.last_finalized_sequence is not None and seq <= self.last_finalized_sequence:
            return None
        if (candidate.epoch, seq) in self.finalized_sequences:
            return None
        if child_hash is None:
            identity = "|".join((str(candidate.epoch), parent, str(seq),
                                 candidate.payload_digest.lower(), candidate.tx_hash.lower()))
            provisional_id = hashlib.sha256(identity.encode()).hexdigest()
            key = f"provisional:{provisional_id}"
        else:
            provisional_id = None
            key = f"canonical:{candidate.epoch}|{child_hash}|{candidate.tx_hash.lower()}"
        if key in self.seen:
            return None
        self.seen.add(key)
        pending_entry = {"epoch": candidate.epoch, "feed_sequence": seq,
                         "parent_hash": parent, "claimed_child_hash": child_hash,
                         "payload_digest": candidate.payload_digest.lower() if candidate.payload_digest else None,
                         "tx_hash": candidate.tx_hash.lower(), "provisional_id": provisional_id,
                         "status": "provisional" if child_hash is None else "child_hash_claimed"}
        self.pending.setdefault((candidate.epoch, seq), []).append(pending_entry)
        return {"kind": "pre_evaluation_intent", "epoch": candidate.epoch,
                "block_number": candidate.block_number, "feed_sequence": seq,
                "block_hash": child_hash, "parent_hash": parent,
                "payload_digest": pending_entry["payload_digest"],
                "provisional": child_hash is None, "provisional_id": provisional_id,
                "trigger_tx_hash": candidate.tx_hash.lower(),
                "trigger_tx_index": candidate.tx_index,
                "evaluation_entry": "block_final_shared_evaluator",
                "send_path": "not_invoked"}

    def on_reorg(self, new_epoch: int, canonical_parent_hash: str,
                 orphaned_block_hashes: list[str]) -> None:
        self.orphaned.update(h.lower() for h in orphaned_block_hashes)
        for entries in self.pending.values():
            for entry in entries:
                if entry["epoch"] != new_epoch:
                    entry["status"] = "revoked_by_reorg"
                    self.revoked.append(dict(entry))
        self.epoch = new_epoch
        self.canonical_parent_hash = canonical_parent_hash.lower()
        self.last_finalized_sequence = None
        # Old keys remain for audit; epoch namespaces prevent replay.

    def on_block_final(self, epoch: int, block_hash: str,
                       feed_sequence: Optional[int] = None,
                       parent_hash: Optional[str] = None,
                       payload_digest: Optional[str] = None) -> bool:
        canonical_hash = block_hash.lower()
        if epoch != self.epoch or canonical_hash in self.orphaned:
            return False
        if feed_sequence is None:
            # Legacy known-child API: require an offered candidate with this
            # exact child hash; never close the gate for an unrelated hash.
            matches = [(key, entries) for key, entries in self.pending.items()
                       if key[0] == epoch and any(e["claimed_child_hash"] == canonical_hash for e in entries)]
            if len(matches) != 1:
                return False
            seq_key, entries = matches[0]
            feed_sequence = seq_key[1]
        else:
            seq_key = (epoch, feed_sequence)
            entries = self.pending.get(seq_key, [])
        if not entries or seq_key in self.finalized_sequences:
            return False

        checked = []
        for entry in entries:
            reason = None
            if entry["claimed_child_hash"] and entry["claimed_child_hash"] != canonical_hash:
                reason = "canonical_child_hash_conflict"
            elif entry["claimed_child_hash"] is None and not parent_hash:
                reason = "canonical_parent_hash_missing"
            elif parent_hash and entry["parent_hash"] != parent_hash.lower():
                reason = "canonical_parent_hash_conflict"
            elif entry["claimed_child_hash"] is None and (
                    not payload_digest or entry["payload_digest"] != payload_digest.lower()):
                reason = "canonical_payload_digest_missing_or_conflict"
            checked.append((entry, reason))

        all_match = all(reason is None for _, reason in checked)
        if not all_match:
            for entry, reason in checked:
                entry["status"] = "revoked:" + (reason or "canonical_sequence_conflict")
                self.revoked.append(dict(entry))
        else:
            for entry, _ in checked:
                entry["status"] = "canonical_confirmed"
                entry["canonical_child_hash"] = canonical_hash
                self.confirmed.append(dict(entry))

        # A canonical block-final advances the head even when it invalidates a
        # provisional prediction; only that sequence is closed, not the feed.
        self.finalized_sequences.add((epoch, feed_sequence))
        self.last_finalized_sequence = max(self.last_finalized_sequence or feed_sequence, feed_sequence)
        self.canonical_parent_hash = canonical_hash
        return all_match

    def begin_epoch(self, epoch: int, canonical_parent_hash: str) -> None:
        self.epoch = epoch
        self.canonical_parent_hash = canonical_parent_hash.lower()
        self.last_finalized_sequence = None
        self.active = True
