"""Trusted out-of-workspace HMAC-signed approval store for gated C2/C3 tiers (P0-05)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .expiry_guard import parse_iso_dt, strip_variant


@dataclass
class ApprovalRecord:
    approval_id: str
    task_id: str
    model_id: str
    max_budget: float
    unit: str
    issued_at: str
    expires_at: str
    status: str  # "APPROVED" | "REVOKED"
    issued_by: str = "operator"
    signature: str = ""

    def canonical_payload(self) -> str:
        return "|".join(
            [
                self.approval_id,
                self.task_id,
                self.model_id,
                f"{float(self.max_budget):.6f}",
                self.unit,
                self.issued_at,
                self.expires_at,
                self.status,
                self.issued_by,
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ApprovalRecord:
        return cls(
            approval_id=str(data["approval_id"]),
            task_id=str(data["task_id"]),
            model_id=str(data["model_id"]),
            max_budget=float(data["max_budget"]),
            unit=str(data.get("unit") or "unknown"),
            issued_at=str(data["issued_at"]),
            expires_at=str(data["expires_at"]),
            status=str(data["status"]),
            issued_by=str(data.get("issued_by") or "operator"),
            signature=str(data.get("signature") or ""),
        )


class TrustedApprovalStore:
    """Out-of-workspace HMAC-signed approval registry binding task_id, model_id, budget, expiry, and status."""

    def __init__(self, store_dir: Path | str, *, secret_key: bytes | None = None) -> None:
        self.store_dir = Path(store_dir).resolve()
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self.records_path = self.store_dir / "approvals.json"
        self.key_path = self.store_dir / ".approval_hmac.key"
        if secret_key is not None:
            self._secret = bytes(secret_key)
        elif self.key_path.exists():
            self._secret = bytes.fromhex(self.key_path.read_text(encoding="utf-8").strip())
        else:
            self._secret = secrets.token_bytes(32)
            self.key_path.write_text(self._secret.hex() + "\n", encoding="utf-8")
            try:
                os.chmod(self.key_path, 0o600)
            except OSError:
                pass

    def ensure_outside_workspace(self, workspace_dir: Path | str) -> bool:
        ws = Path(workspace_dir).resolve()
        try:
            self.store_dir.relative_to(ws)
            return False  # store is dangerously inside worker workspace!
        except ValueError:
            pass
        try:
            ws.relative_to(self.store_dir)
            return False  # workspace encloses approval store!
        except ValueError:
            pass
        return True

    def _sign(self, rec: ApprovalRecord) -> str:
        return hmac.new(self._secret, rec.canonical_payload().encode("utf-8"), hashlib.sha256).hexdigest()

    def _load_all(self) -> dict[str, dict[str, Any]]:
        if not self.records_path.exists():
            return {}
        data = json.loads(self.records_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Corrupt approval store: {self.records_path}")
        return data

    def _save_all(self, data: dict[str, Any]) -> None:
        tmp = self.records_path.with_name(f"{self.records_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.records_path)

    def issue_approval(
        self,
        *,
        task_id: str,
        model_id: str,
        max_budget: float,
        unit: str = "usd",
        ttl_seconds: int = 3600,
        issued_by: str = "operator",
        approval_id: str | None = None,
        now: datetime | None = None,
    ) -> ApprovalRecord:
        cur = now or datetime.now(timezone(timedelta(hours=8)))
        if cur.tzinfo is None:
            cur = cur.replace(tzinfo=timezone(timedelta(hours=8)))
        exp = cur + timedelta(seconds=ttl_seconds)
        rec = ApprovalRecord(
            approval_id=approval_id or f"apr-{secrets.token_hex(12)}",
            task_id=task_id,
            model_id=model_id,
            max_budget=float(max_budget),
            unit=unit,
            issued_at=cur.isoformat(),
            expires_at=exp.isoformat(),
            status="APPROVED",
            issued_by=issued_by,
        )
        rec.signature = self._sign(rec)
        all_recs = self._load_all()
        all_recs[rec.approval_id] = rec.to_dict()
        self._save_all(all_recs)
        return rec

    def revoke_approval(self, approval_id: str) -> bool:
        all_recs = self._load_all()
        raw = all_recs.get(approval_id)
        if not isinstance(raw, dict):
            return False
        rec = ApprovalRecord.from_dict(raw)
        rec.status = "REVOKED"
        rec.signature = self._sign(rec)
        all_recs[approval_id] = rec.to_dict()
        self._save_all(all_recs)
        return True

    def verify(
        self,
        *,
        approval_id: str | None,
        task_id: str,
        model_id: str,
        requested_budget: float,
        requested_unit: str | None = None,
        workspace_dir: Path | str | None = None,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        if workspace_dir is not None and not self.ensure_outside_workspace(workspace_dir):
            return False, "approval_store_inside_workspace_untrusted"
        if not approval_id:
            return False, "missing_approval_id"
        try:
            all_recs = self._load_all()
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return False, f"corrupt_approval_store:{exc}"
        raw = all_recs.get(approval_id)
        if not isinstance(raw, dict):
            return False, f"approval_not_found:{approval_id}"
        try:
            rec = ApprovalRecord.from_dict(raw)
        except (KeyError, TypeError, ValueError) as exc:
            return False, f"malformed_approval_record:{exc}"

        expected_sig = self._sign(rec)
        if not hmac.compare_digest(rec.signature, expected_sig):
            return False, "approval_hmac_signature_invalid"
        if rec.status != "APPROVED":
            return False, f"approval_not_active:{rec.status}"
        if rec.task_id != task_id:
            return False, f"approval_task_mismatch:{rec.task_id}!={task_id}"
        if strip_variant(rec.model_id) != strip_variant(model_id) and rec.model_id != model_id:
            return False, f"approval_model_mismatch:{rec.model_id}!={model_id}"
        if requested_unit and rec.unit != "unknown" and rec.unit != requested_unit:
            return False, f"approval_unit_mismatch:{rec.unit}!={requested_unit}"
        if float(requested_budget) > float(rec.max_budget) + 1e-9:
            return False, f"approval_budget_exceeded:{requested_budget}>{rec.max_budget}"

        exp_dt = parse_iso_dt(rec.expires_at)
        cur = now or datetime.now(timezone(timedelta(hours=8)))
        if cur.tzinfo is None:
            cur = cur.replace(tzinfo=timezone(timedelta(hours=8)))
        if exp_dt is None or cur >= exp_dt:
            return False, f"approval_expired:{rec.expires_at}"
        return True, "approved"
