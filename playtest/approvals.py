"""补丁审批状态机：pending → approved/rejected → reverted。"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from dataclasses import dataclass, replace


_APPROVAL_KEY = secrets.token_bytes(32)
_CONSUMED_NONCES: set[str] = set()
_CONSUMED_LOCK = threading.Lock()


@dataclass(frozen=True)
class PatchProposal:
    old: str
    new: str
    risk: str = "medium"
    status: str = "pending"
    reason: str = ""


@dataclass(frozen=True)
class ApprovalToken:
    pack_id: str
    pack_sha256: str
    source_digest: str
    path: str
    old: str
    new: str
    old_sha256: str
    new_sha256: str
    proposer: str
    risk: str
    status: str = "pending"
    reason: str = ""
    nonce: str = ""
    signature: str = ""


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _payload(token: ApprovalToken) -> dict:
    return {
        "pack_id": token.pack_id,
        "pack_sha256": token.pack_sha256,
        "source_digest": token.source_digest,
        "path": token.path,
        "old": token.old,
        "new": token.new,
        "old_sha256": token.old_sha256,
        "new_sha256": token.new_sha256,
        "proposer": token.proposer,
        "risk": token.risk,
        "status": token.status,
        "reason": token.reason,
        "nonce": token.nonce,
    }


def _sign(token: ApprovalToken) -> str:
    message = json.dumps(_payload(token), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return hmac.new(_APPROVAL_KEY, message, hashlib.sha256).hexdigest()


def _signed(token: ApprovalToken) -> bool:
    return bool(token.nonce) and bool(token.signature) and hmac.compare_digest(
        token.signature, _sign(token))


def issue_approval(*, pack_id: str, pack_sha256: str, source_digest: str, path: str,
                   old: str, new: str, proposer: str, risk: str) -> ApprovalToken:
    token = ApprovalToken(
        pack_id=pack_id,
        pack_sha256=pack_sha256,
        source_digest=source_digest,
        path=path,
        old=old,
        new=new,
        old_sha256=_sha256(old),
        new_sha256=_sha256(new),
        proposer=proposer,
        risk=risk,
        nonce=secrets.token_hex(16),
    )
    return replace(token, signature=_sign(token))


def verify_approval(token: ApprovalToken, *, pack_id: str, pack_sha256: str,
                    source_digest: str, path: str, old: str, new: str,
                    proposer: str, risk: str) -> bool:
    return (
        _signed(token)
        and token.status == "approved"
        and token.pack_id == pack_id
        and token.pack_sha256 == pack_sha256
        and token.source_digest == source_digest
        and token.path == path
        and token.old == old
        and token.new == new
        and token.old_sha256 == _sha256(old)
        and token.new_sha256 == _sha256(new)
        and token.proposer == proposer
        and token.risk == risk
    )


def transition_approval(token: ApprovalToken, action: str) -> ApprovalToken:
    if not _signed(token):
        raise ValueError("invalid approval signature")
    allowed = {
        ("pending", "approve"): "approved",
        ("pending", "reject"): "rejected",
        ("approved", "revert"): "reverted",
    }
    if (token.status, action) not in allowed:
        raise ValueError(f"illegal approval transition {token.status} -> {action}")
    updated = replace(token, status=allowed[(token.status, action)])
    return replace(updated, signature=_sign(updated))


def consume_approval(token: ApprovalToken, action: str) -> ApprovalToken:
    updated = transition_approval(token, action)
    with _CONSUMED_LOCK:
        if token.nonce in _CONSUMED_NONCES:
            raise ValueError("approval token already consumed")
        _CONSUMED_NONCES.add(token.nonce)
    return updated


def evaluate_risk(old: str, new: str) -> str:
    if old == new:
        return "low"
    if len(new) > 400 or "\n" in new:
        return "high"
    return "medium"


def transition(proposal: PatchProposal, action: str) -> PatchProposal:
    allowed = {
        ("pending", "approve"): "approved",
        ("pending", "reject"): "rejected",
        ("approved", "revert"): "reverted",
    }
    if (proposal.status, action) not in allowed:
        raise ValueError(f"illegal transition {proposal.status} -> {action}")
    return replace(proposal, status=allowed[(proposal.status, action)])
