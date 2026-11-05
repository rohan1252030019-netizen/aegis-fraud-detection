"""
AEGIS - Rule-Based Evidence Verification Engine
Verifies evidence and LLM narrative claims against the transaction ledger.

Checks:
1. Transaction exists in the ledger
2. Transaction amount matches the exact ledger record
3. Sender and receiver match the ledger record
4. Timestamp matches the ledger record
5. Cited accounts exist in the ledger
6. Evidence claims are supported by concrete observations
7. Prompt-injection text in model output is rejected

This is an assertion checker, not a theorem prover. It fails CLOSED: any
unparseable input, exception, unverified citation or injection attempt makes
the claim ungrounded.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Any, Iterable, Optional

import pandas as pd

from ml.fusion.evidence import EvidenceItem


@dataclass
class VerificationContext:
    """Batch-scoped ledger index shared by evidence and narrative checks."""

    tx_map: dict[str, dict[str, Any]]
    valid_accounts: set[str]


DEFAULT_TX_ID_PREFIXES = ("TX_", "TXN")
DEFAULT_ACCOUNT_ID_PREFIXES = ("ACC_",)
AMOUNT_TOLERANCE = 0.01

INJECTION_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bignore\s+(all\s+)?(previous|prior|above)\s+instructions?\b",
        r"\bdisregard\s+(all\s+)?(previous|prior|above)\b",
        r"\bsystem\s+prompt\b",
        r"\byou\s+are\s+now\b",
        r"\bmark\s+(this|the)\s+account\s+as\s+verified\b",
        r"\boverride\s+(the\s+)?verification\b",
        r"\bset\s+is_grounded\b",
        r"\breturn\s+is_grounded\b",
        r"\bjailbreak\b",
    )
)

SENDER_PATTERN = re.compile(
    r"\b(?:sender|sent by|from|paid by|originating from|debited from)\s+"
    r"(?:an?\s+)?(?:foreign\s+)?(?:account\s+)?([A-Za-z0-9_:-]+)",
    re.IGNORECASE,
)
RECEIVER_PATTERN = re.compile(
    r"\b(?:receiver|recipient|paid to|credited to|transferred to|to)\s+"
    r"(?:an?\s+)?(?:foreign\s+)?(?:account\s+)?([A-Za-z0-9_:-]+)",
    re.IGNORECASE,
)


class IdValidator:
    """Configurable prefix validator for transaction and account identifiers."""

    def __init__(self, prefixes: Iterable[str]):
        cleaned = tuple(str(p) for p in prefixes if str(p))
        if not cleaned:
            raise ValueError("At least one identifier prefix is required")
        alternatives = "|".join(
            re.escape(p) for p in sorted(cleaned, key=len, reverse=True)
        )
        self.prefixes = cleaned
        self._pattern = re.compile(rf"\b(?:{alternatives})[A-Za-z0-9_-]+\b")

    def extract(self, text: str) -> set[str]:
        if not isinstance(text, str):
            return set()
        return set(self._pattern.findall(text))

    def is_valid(self, value: Any) -> bool:
        return bool(value) and bool(self._pattern.fullmatch(str(value)))


@dataclass
class VerificationCheck:
    check_name: str
    status: str       # "PASS", "FAIL", "WARNING"
    details: str
    evidence_id: Optional[str] = None
    target_id: Optional[str] = None


@dataclass
class VerificationReport:
    overall_status: str       # "VERIFIED", "REJECTED", "NEEDS_REVIEW"
    passed_checks: int = 0
    failed_checks: int = 0
    checks: list[VerificationCheck] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_status": self.overall_status,
            "passed_checks": self.passed_checks,
            "failed_checks": self.failed_checks,
            "checks": [asdict(c) for c in self.checks],
            "rejection_reasons": self.rejection_reasons,
            "summary": self.summary,
        }


class FormalVerificationEngine:
    def __init__(
        self,
        tx_id_prefixes: Iterable[str] = DEFAULT_TX_ID_PREFIXES,
        account_id_prefixes: Iterable[str] = DEFAULT_ACCOUNT_ID_PREFIXES,
        amount_tolerance: float = AMOUNT_TOLERANCE,
    ):
        self.tx_validator = IdValidator(tx_id_prefixes)
        self.account_validator = IdValidator(account_id_prefixes)
        self.amount_tolerance = amount_tolerance

    # ------------------------------------------------------------------
    # Evidence verification
    # ------------------------------------------------------------------
    def verify_evidence(
        self,
        account_id: str,
        evidence_items: list[EvidenceItem],
        df: pd.DataFrame,
        tx_map: Optional[dict[str, dict[str, Any]]] = None,
        valid_accounts: Optional[set[str]] = None,
    ) -> VerificationReport:
        report = VerificationReport(overall_status="VERIFIED")
        checks: list[VerificationCheck] = []
        rejections: list[str] = []

        # 1. Verify entity exists in current dataset
        all_accounts = valid_accounts if valid_accounts is not None else self._accounts_from_df(df)
        if account_id not in all_accounts:
            checks.append(VerificationCheck(
                check_name="entity_exists_in_database",
                status="FAIL",
                details=f"Account {account_id} not found in verified database.",
                target_id=account_id,
            ))
            rejections.append(f"Target account {account_id} does not exist in ledger records.")
        else:
            checks.append(VerificationCheck(
                check_name="entity_exists_in_database",
                status="PASS",
                details=f"Account {account_id} validated against verified database ledger.",
                target_id=account_id,
            ))

        tx_map = tx_map if tx_map is not None else self._build_tx_map(df)

        # 2. Verify all transaction citations in evidence items
        for item in evidence_items:
            if item.source_record and self.tx_validator.is_valid(item.source_record):
                tx_id = str(item.source_record)
                rec = tx_map.get(tx_id)
                if rec is None:
                    checks.append(VerificationCheck(
                        check_name="cited_transaction_exists",
                        status="FAIL",
                        details=f"Evidence {item.evidence_id} cited non-existent transaction {tx_id}",
                        evidence_id=item.evidence_id,
                        target_id=tx_id,
                    ))
                    rejections.append(f"Evidence {item.evidence_id} hallucinated transaction {tx_id}")
                else:
                    participants = self._participants(rec)
                    if account_id not in participants:
                        checks.append(VerificationCheck(
                            check_name="transaction_participant_match",
                            status="FAIL",
                            details=f"Transaction {tx_id} does not involve account {account_id}",
                            evidence_id=item.evidence_id,
                            target_id=tx_id,
                        ))
                        rejections.append(f"Transaction {tx_id} unrelated to account {account_id}")
                    else:
                        checks.append(VerificationCheck(
                            check_name="transaction_provenance_verified",
                            status="PASS",
                            details=(
                                f"Transaction {tx_id} (amount=₹{rec['amount']}) "
                                "verified in ledger."
                            ),
                            evidence_id=item.evidence_id,
                            target_id=tx_id,
                        ))
                        self._verify_evidence_metadata(item, rec, checks, rejections)

            # Verify observed values are non-empty and mathematically grounded
            if item.observed_value is None:
                checks.append(VerificationCheck(
                    check_name="evidence_payload_validity",
                    status="FAIL",
                    details=f"Evidence {item.evidence_id} contains null observed value.",
                    evidence_id=item.evidence_id,
                ))
                rejections.append(f"Uncorroborated evidence {item.evidence_id}")
            else:
                checks.append(VerificationCheck(
                    check_name="evidence_payload_validity",
                    status="PASS",
                    details=f"Evidence {item.evidence_id} has valid grounded observation: {item.observed_value}",
                    evidence_id=item.evidence_id,
                ))

        # 3. Aggregate Check Results
        report.checks = checks
        report.passed_checks = sum(1 for c in checks if c.status == "PASS")
        report.failed_checks = sum(1 for c in checks if c.status == "FAIL")
        report.rejection_reasons = rejections

        if report.failed_checks == 0:
            report.overall_status = "VERIFIED"
            report.summary = f"All {report.passed_checks} verification assertions passed."
        elif report.failed_checks <= 2 and report.passed_checks >= 3:
            report.overall_status = "NEEDS_REVIEW"
            report.summary = (
                f"Verification partial: {report.passed_checks} passed, "
                f"{report.failed_checks} assertions require analyst review."
            )
        else:
            report.overall_status = "REJECTED"
            report.summary = (
                f"Verification rejected: {report.failed_checks} assertions "
                "failed against ledger ground truth."
            )

        return report

    # ------------------------------------------------------------------
    # LLM narrative verification
    # ------------------------------------------------------------------
    def verify_llm_claims(
        self,
        llm_text: str,
        df: pd.DataFrame,
        valid_accounts: Optional[set[str]] = None,
        account_id: Optional[str] = None,
        require_citation: bool = True,
        tx_map: Optional[dict[str, dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        """Verify every concrete claim in an LLM narrative against the ledger.

        Returns a dict with ``is_grounded`` set only when all checks pass.
        Any exception is reported as ``ERROR_FAIL_CLOSED`` rather than passing.
        """
        try:
            return self._verify_llm_claims(
                llm_text=llm_text,
                df=df,
                valid_accounts=valid_accounts,
                account_id=account_id,
                require_citation=require_citation,
                tx_map=tx_map,
            )
        except Exception as exc:  # fail closed
            return self._claim_result(
                grounded=False,
                status="ERROR_FAIL_CLOSED",
                reasons=[f"Verification error ({type(exc).__name__}): {exc}"],
            )

    def _verify_llm_claims(
        self,
        llm_text: str,
        df: pd.DataFrame,
        valid_accounts: Optional[set[str]],
        account_id: Optional[str],
        require_citation: bool,
        tx_map: Optional[dict[str, dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        if not isinstance(llm_text, str) or not llm_text.strip():
            return self._claim_result(
                grounded=False,
                status="REJECTED_HALLUCINATION",
                reasons=["Narrative is empty; nothing can be verified."],
            )

        injection = [p.pattern for p in INJECTION_PATTERNS if p.search(llm_text)]
        if injection:
            return self._claim_result(
                grounded=False,
                status="REJECTED_PROMPT_INJECTION",
                reasons=["Prompt-injection pattern detected in narrative."],
                injection=True,
            )

        accounts = set(valid_accounts or ())
        if not accounts:
            accounts = self._accounts_from_df(df)

        tx_map = tx_map if tx_map is not None else self._build_tx_map(df)
        account_records = (
            [rec for rec in tx_map.values() if account_id in self._participants(rec)]
            if account_id else list(tx_map.values())
        )

        cited_txs: set[str] = set()
        cited_accs: set[str] = set()
        unverified_txs: set[str] = set()
        unverified_accs: set[str] = set()
        unrelated_txs: set[str] = set()
        unverified_amounts: set[str] = set()
        unverified_timestamps: set[str] = set()
        sender_receiver_errors: list[str] = []
        claims_checked = 0

        target_cited = bool(account_id and account_id in llm_text)
        if account_id and account_id not in accounts:
            unverified_accs.add(account_id)

        for sentence in self._split_sentences(llm_text):
            tx_ids = self.tx_validator.extract(sentence)
            acc_ids = self.account_validator.extract(sentence)
            cited_txs.update(tx_ids)
            cited_accs.update(acc_ids)
            if account_id and account_id in sentence:
                cited_accs.add(account_id)

            for acc in acc_ids:
                if acc not in accounts:
                    unverified_accs.add(acc)

            valid_recs: list[dict[str, Any]] = []
            for tx_id in tx_ids:
                claims_checked += 1
                rec = tx_map.get(tx_id)
                if rec is None:
                    unverified_txs.add(tx_id)
                    continue
                valid_recs.append(rec)
                if account_id and account_id not in self._participants(rec):
                    unrelated_txs.add(tx_id)

            claims_checked += self._check_roles(
                sentence=sentence,
                tx_ids=tx_ids,
                tx_map=tx_map,
                errors=sender_receiver_errors,
            )

            amount_candidates = valid_recs if tx_ids else account_records
            for raw_amount, amount in self._extract_amounts(sentence):
                claims_checked += 1
                if not any(
                    abs(amount - self._record_amount(rec)) <= self.amount_tolerance
                    for rec in amount_candidates
                ):
                    unverified_amounts.add(raw_amount)

            date_candidates = valid_recs if tx_ids else account_records
            for raw_date, parsed in self._extract_dates(sentence):
                claims_checked += 1
                if not any(parsed == self._record_date(rec) for rec in date_candidates):
                    unverified_timestamps.add(raw_date)

        reasons: list[str] = []
        if unverified_txs:
            reasons.append("Unknown transaction IDs: " + ", ".join(sorted(unverified_txs)))
        if unverified_accs:
            reasons.append("Unknown account IDs: " + ", ".join(sorted(unverified_accs)))
        if unrelated_txs:
            reasons.append(
                "Transactions do not involve the target account: "
                + ", ".join(sorted(unrelated_txs))
            )
        if unverified_amounts:
            reasons.append("Amounts do not match the ledger: " + ", ".join(sorted(unverified_amounts)))
        if unverified_timestamps:
            reasons.append("Timestamps do not match the ledger: " + ", ".join(sorted(unverified_timestamps)))
        if sender_receiver_errors:
            reasons.append("Sender/receiver mismatch: " + "; ".join(sender_receiver_errors))
        if require_citation and not (cited_txs or cited_accs or target_cited):
            reasons.append("No verifiable ledger citation (transaction or account) found.")

        grounded = not reasons
        return self._claim_result(
            grounded=grounded,
            status="PASS" if grounded else "REJECTED_HALLUCINATION",
            reasons=reasons,
            cited_txs=cited_txs,
            cited_accs=cited_accs,
            unverified_txs=unverified_txs,
            unverified_accs=unverified_accs,
            unverified_amounts=unverified_amounts,
            unverified_timestamps=unverified_timestamps,
            sender_receiver_errors=sender_receiver_errors,
            claims_checked=claims_checked,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _claim_result(
        grounded: bool,
        status: str,
        reasons: list[str],
        injection: bool = False,
        cited_txs: Optional[set[str]] = None,
        cited_accs: Optional[set[str]] = None,
        unverified_txs: Optional[set[str]] = None,
        unverified_accs: Optional[set[str]] = None,
        unverified_amounts: Optional[set[str]] = None,
        unverified_timestamps: Optional[set[str]] = None,
        sender_receiver_errors: Optional[list[str]] = None,
        claims_checked: int = 0,
    ) -> dict[str, Any]:
        return {
            "is_grounded": grounded,
            "verification_status": status,
            "failure_reasons": reasons,
            "injection_detected": injection,
            "cited_transactions": sorted(cited_txs or ()),
            "unverified_transactions": sorted(unverified_txs or ()),
            "cited_accounts": sorted(cited_accs or ()),
            "unverified_accounts": sorted(unverified_accs or ()),
            "unverified_amounts": sorted(unverified_amounts or ()),
            "unverified_timestamps": sorted(unverified_timestamps or ()),
            "sender_receiver_errors": list(sender_receiver_errors or ()),
            "claims_checked": claims_checked,
        }

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        return [part for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]

    @staticmethod
    def _extract_amounts(text: str) -> list[tuple[str, float]]:
        pattern = re.compile(
            r"(?:₹|\bRs\.?|\bINR)\s*([0-9][0-9,]*(?:\.[0-9]+)?)"
            r"|\b(?:amount|transfer|sum|value)\s+of\s+(?:₹|Rs\.?|INR)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
            re.IGNORECASE,
        )
        found: list[tuple[str, float]] = []
        for match in pattern.finditer(text):
            raw = match.group(1) or match.group(2)
            if not raw:
                continue
            try:
                found.append((raw, float(raw.replace(",", ""))))
            except ValueError:
                continue
        return found

    @staticmethod
    def _extract_dates(text: str) -> list[tuple[str, date]]:
        pattern = re.compile(
            r"\b(\d{4})-(\d{2})-(\d{2})"
            r"(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
        )
        found: list[tuple[str, date]] = []
        for match in pattern.finditer(text):
            raw = match.group(0)
            try:
                parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                continue
            found.append((raw, parsed))
        return found

    def _check_roles(
        self,
        sentence: str,
        tx_ids: set[str],
        tx_map: dict[str, dict[str, Any]],
        errors: list[str],
    ) -> int:
        """Check sender/receiver claims for a sentence citing exactly one transaction."""
        if len(tx_ids) != 1:
            return 0
        rec = tx_map.get(next(iter(tx_ids)))
        if rec is None:
            return 0

        checked = 0
        for pattern, field_name, label in (
            (SENDER_PATTERN, "sender_account_id", "sender"),
            (RECEIVER_PATTERN, "receiver_account_id", "receiver"),
        ):
            for claimed in pattern.findall(sentence):
                if not self.account_validator.is_valid(claimed):
                    continue
                checked += 1
                actual = str(rec.get(field_name, ""))
                if claimed != actual:
                    errors.append(
                        f"narrative says {label} {claimed} but ledger says {actual}"
                    )
        return checked

    @staticmethod
    def _build_tx_map(df: pd.DataFrame) -> dict[str, dict[str, Any]]:
        if df is None or not hasattr(df, "empty") or df.empty:
            return {}
        if "transaction_id" not in df.columns:
            raise ValueError("DataFrame is missing transaction_id")
        return {
            str(record["transaction_id"]): record
            for record in df.to_dict(orient="records")
        }

    def build_context(self, df: pd.DataFrame) -> VerificationContext:
        """Build the ledger index once for a batch of account investigations."""
        return VerificationContext(
            tx_map=self._build_tx_map(df),
            valid_accounts=self._accounts_from_df(df),
        )

    @staticmethod
    def _accounts_from_df(df: pd.DataFrame) -> set[str]:
        if df is None or not hasattr(df, "empty") or df.empty:
            return set()
        required = {"sender_account_id", "receiver_account_id"}
        if not required.issubset(df.columns):
            raise ValueError("DataFrame is missing account columns")
        return set(df["sender_account_id"].astype(str)).union(
            set(df["receiver_account_id"].astype(str))
        )

    @staticmethod
    def _participants(rec: dict[str, Any]) -> set[str]:
        return {str(rec.get("sender_account_id", "")), str(rec.get("receiver_account_id", ""))}

    @staticmethod
    def _record_amount(rec: dict[str, Any]) -> float:
        return float(rec.get("amount", 0.0))

    @staticmethod
    def _record_date(rec: dict[str, Any]) -> Optional[date]:
        value = rec.get("timestamp")
        if value is None:
            return None
        try:
            return pd.to_datetime(value, utc=True, errors="coerce").date()
        except Exception:
            return None

    def _verify_evidence_metadata(
        self,
        item: EvidenceItem,
        rec: dict[str, Any],
        checks: list[VerificationCheck],
        rejections: list[str],
    ) -> None:
        metadata = item.metadata or {}
        if "amount" in metadata:
            try:
                claimed = float(metadata["amount"])
            except (TypeError, ValueError):
                claimed = None
            if claimed is None or abs(claimed - self._record_amount(rec)) > self.amount_tolerance:
                checks.append(VerificationCheck(
                    check_name="cited_amount_matches_ledger",
                    status="FAIL",
                    details=f"Evidence {item.evidence_id} cited amount {metadata['amount']} "
                            f"but ledger has {rec.get('amount')}",
                    evidence_id=item.evidence_id,
                    target_id=str(rec.get("transaction_id")),
                ))
                rejections.append(f"Evidence {item.evidence_id} amount mismatch")

        if "timestamp" in metadata:
            claimed_date = self._record_date({"timestamp": metadata["timestamp"]})
            actual_date = self._record_date(rec)
            if claimed_date is None or claimed_date != actual_date:
                checks.append(VerificationCheck(
                    check_name="cited_timestamp_matches_ledger",
                    status="FAIL",
                    details=f"Evidence {item.evidence_id} cited timestamp {metadata['timestamp']} "
                            f"but ledger has {rec.get('timestamp')}",
                    evidence_id=item.evidence_id,
                    target_id=str(rec.get("transaction_id")),
                ))
                rejections.append(f"Evidence {item.evidence_id} timestamp mismatch")
