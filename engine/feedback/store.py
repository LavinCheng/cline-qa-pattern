"""Relational feedback, versioned pattern edits and governed personal/team memory.

Implements docs/engineer-feedback.md using stdlib sqlite3:
- Strict (tenant, project, user) isolation checked BEFORE returning any record.
- Preview/confirm edits with optimistic concurrency (CAS), idempotency keys and
  branch-change interception (e.g. moving A's top edge from h=20 to h=19 flips Q).
- Personal display preferences, version-matched extra_case templates, maintainer
  approval bound to content SHA-256, revocation and RULE_DISPUTE routing.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import uuid

from . import FeedbackError


@dataclass(frozen=True)
class ActorContext:
    tenant: str
    project: str
    user: str
    role: str = "engineer"  # engineer | maintainer | viewer


def _digest(payload) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _apply_edit(boxes: list[list], op: dict, grid_nm: int) -> list[list]:
    """Apply a grid-aligned resize_edge or translate operation to a copy of boxes."""
    kind = op.get("op")
    target_layer = op.get("layer")
    target_idx = int(op.get("index", 0))
    updated = [list(b) for b in boxes]
    matched = [i for i, b in enumerate(updated) if target_layer is None or b[0] == target_layer]
    if target_idx < 0 or target_idx >= len(matched):
        raise FeedbackError("OBJECT_NOT_FOUND")
    box = updated[matched[target_idx]]
    if kind == "resize_edge":
        edge = op.get("edge")
        delta = int(op["deltaGrid"]) * grid_nm
        if edge == "left":
            box[1] += delta
        elif edge == "bottom":
            box[2] += delta
        elif edge == "right":
            box[3] += delta
        elif edge == "top":
            box[4] += delta
        else:
            raise FeedbackError("INVALID_OPERATION")
        if box[1] >= box[3] or box[2] >= box[4]:
            raise FeedbackError("DEGENERATE_BOX")
    elif kind == "translate":
        dx = int(op.get("dxGrid", 0)) * grid_nm
        dy = int(op.get("dyGrid", 0)) * grid_nm
        box[1] += dx
        box[2] += dy
        box[3] += dx
        box[4] += dy
    else:
        raise FeedbackError("INVALID_OPERATION")
    return updated


class FeedbackStore:
    """SQLite-backed versioned edit and governed memory store."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS pattern_revision (
                pattern_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                project TEXT NOT NULL,
                parent_revision INTEGER,
                rule_revision TEXT NOT NULL,
                plan_id TEXT NOT NULL,
                grid_nm INTEGER NOT NULL,
                status TEXT NOT NULL,
                boxes_json TEXT NOT NULL,
                branch_json TEXT NOT NULL,
                intent TEXT NOT NULL,
                drc_result_json TEXT,
                created_by TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (pattern_id, revision)
            );
            CREATE TABLE IF NOT EXISTS feedback_event (
                feedback_id TEXT PRIMARY KEY,
                tenant TEXT NOT NULL,
                project TEXT NOT NULL,
                actor_user TEXT NOT NULL,
                pattern_id TEXT NOT NULL,
                base_revision INTEGER NOT NULL,
                result_revision INTEGER,
                kind TEXT NOT NULL,
                diff_json TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memory_policy (
                policy_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                scope TEXT NOT NULL,
                kind TEXT NOT NULL,
                tenant TEXT NOT NULL,
                project TEXT NOT NULL,
                owner_user TEXT NOT NULL,
                match_json TEXT NOT NULL,
                action_json TEXT NOT NULL,
                require_json TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (policy_id, version)
            );
            CREATE TABLE IF NOT EXISTS application_log (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                policy_id TEXT NOT NULL,
                policy_version INTEGER NOT NULL,
                adopted INTEGER NOT NULL,
                reason TEXT NOT NULL,
                result_revision INTEGER,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS approval (
                approval_id TEXT PRIMARY KEY,
                policy_id TEXT NOT NULL,
                policy_version INTEGER NOT NULL,
                content_sha256 TEXT NOT NULL,
                approver_user TEXT NOT NULL,
                approver_role TEXT NOT NULL,
                decision TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preview_token (
                token TEXT PRIMARY KEY,
                tenant TEXT NOT NULL,
                project TEXT NOT NULL,
                actor_user TEXT NOT NULL,
                pattern_id TEXT NOT NULL,
                base_revision INTEGER NOT NULL,
                payload_sha256 TEXT NOT NULL,
                result_json TEXT NOT NULL,
                expires_at REAL NOT NULL,
                consumed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS idempotency_record (
                tenant TEXT NOT NULL,
                project TEXT NOT NULL,
                actor_user TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                request_sha256 TEXT NOT NULL,
                response_json TEXT NOT NULL,
                PRIMARY KEY (tenant, project, actor_user, idempotency_key)
            );
        """)

    def _require_pattern_row(self, actor: ActorContext, pattern_id: str, revision: int | None = None) -> sqlite3.Row:
        if revision is None:
            row = self._conn.execute(
                "SELECT * FROM pattern_revision WHERE pattern_id = ? ORDER BY revision DESC LIMIT 1",
                (pattern_id,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT * FROM pattern_revision WHERE pattern_id = ? AND revision = ?",
                (pattern_id, revision),
            ).fetchone()
        if row is None:
            raise FeedbackError("PATTERN_NOT_FOUND")
        if row["tenant"] != actor.tenant or row["project"] != actor.project:
            raise FeedbackError("FORBIDDEN")
        return row

    def create_pattern(
        self,
        actor: ActorContext,
        pattern_id: str,
        rule_revision: str,
        plan_id: str,
        grid_nm: int,
        boxes: list[list],
        branch: dict,
        intent: str,
        *,
        revision: int = 1,
    ) -> dict:
        now = time.time()
        self._conn.execute(
            """INSERT INTO pattern_revision
               (pattern_id, revision, tenant, project, parent_revision, rule_revision, plan_id,
                grid_nm, status, boxes_json, branch_json, intent, created_by, created_at)
               VALUES (?, ?, ?, ?, NULL, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, ?)""",
            (
                pattern_id, revision, actor.tenant, actor.project, rule_revision, plan_id,
                grid_nm, json.dumps(boxes), json.dumps(branch), intent, actor.user, now,
            ),
        )
        return {"patternId": pattern_id, "revision": revision, "intent": intent, "branch": branch}

    def get_revision(self, actor: ActorContext, pattern_id: str, revision: int) -> dict:
        row = self._require_pattern_row(actor, pattern_id, revision)
        return {
            "patternId": row["pattern_id"],
            "revision": row["revision"],
            "parentRevision": row["parent_revision"],
            "ruleRevision": row["rule_revision"],
            "boxes": json.loads(row["boxes_json"]),
            "branch": json.loads(row["branch_json"]),
            "intent": row["intent"],
            "status": row["status"],
            "drcResult": json.loads(row["drc_result_json"]) if row["drc_result_json"] else None,
        }

    def preview_modify(
        self,
        actor: ActorContext,
        pattern_id: str,
        expected_revision: int,
        op: dict,
        evaluator,
        *,
        ttl_seconds: float = 300.0,
    ) -> dict:
        row = self._require_pattern_row(actor, pattern_id, expected_revision)
        old_boxes = json.loads(row["boxes_json"])
        old_branch = json.loads(row["branch_json"])
        new_boxes = _apply_edit(old_boxes, op, row["grid_nm"])
        evaluated = evaluator(new_boxes)
        new_branch = evaluated["branch"]
        new_intent = evaluated["intent"]
        branch_changed = (new_branch != old_branch)
        payload = {
            "op": op,
            "oldBoxes": old_boxes,
            "newBoxes": new_boxes,
            "oldBranch": old_branch,
            "newBranch": new_branch,
            "oldIntent": row["intent"],
            "newIntent": new_intent,
            "branchChanged": branch_changed,
            "blockedForOriginalBranch": branch_changed,
            "warning": "适用条件改变，原 Bad 不能继续用于宽度违规测试" if branch_changed else None,
            "candidateKind": "Q_OFF" if branch_changed else None,
        }
        token = uuid.uuid4().hex
        self._conn.execute(
            """INSERT INTO preview_token
               (token, tenant, project, actor_user, pattern_id, base_revision, payload_sha256,
                result_json, expires_at, consumed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
            (
                token, actor.tenant, actor.project, actor.user, pattern_id,
                expected_revision, _digest(payload), json.dumps(payload), time.time() + ttl_seconds,
            ),
        )
        return {"previewId": token, "expectedRevision": expected_revision, **payload}

    def confirm_modify(
        self,
        actor: ActorContext,
        preview_id: str,
        expected_revision: int,
        idempotency_key: str,
        *,
        save_as_new_case: bool = False,
    ) -> dict:
        req_hash = _digest({"previewId": preview_id, "expectedRevision": expected_revision, "saveAsNew": save_as_new_case})
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            # 1. Idempotency check
            idem = self._conn.execute(
                """SELECT request_sha256, response_json FROM idempotency_record
                   WHERE tenant = ? AND project = ? AND actor_user = ? AND idempotency_key = ?""",
                (actor.tenant, actor.project, actor.user, idempotency_key),
            ).fetchone()
            if idem is not None:
                self._conn.execute("COMMIT")
                if idem["request_sha256"] != req_hash:
                    raise FeedbackError("IDEMPOTENCY_CONFLICT")
                return json.loads(idem["response_json"])

            # 2. Preview token check
            tok = self._conn.execute("SELECT * FROM preview_token WHERE token = ?", (preview_id,)).fetchone()
            if tok is None or tok["tenant"] != actor.tenant or tok["project"] != actor.project or tok["actor_user"] != actor.user:
                self._conn.execute("ROLLBACK")
                raise FeedbackError("FORBIDDEN")
            if tok["consumed"] or tok["expires_at"] < time.time():
                self._conn.execute("ROLLBACK")
                raise FeedbackError("PREVIEW_INVALID")

            payload = json.loads(tok["result_json"])
            if payload["branchChanged"] and not save_as_new_case:
                self._conn.execute("ROLLBACK")
                raise FeedbackError("BRANCH_CHANGED")

            # 3. Optimistic concurrency check (CAS)
            latest = self._conn.execute(
                "SELECT * FROM pattern_revision WHERE pattern_id = ? ORDER BY revision DESC LIMIT 1",
                (tok["pattern_id"],),
            ).fetchone()
            if latest is None or latest["revision"] != expected_revision:
                self._conn.execute("ROLLBACK")
                raise FeedbackError("REVISION_CONFLICT")

            now = time.time()
            target_pattern_id = f"{tok['pattern_id']}__{payload['candidateKind']}" if (payload["branchChanged"] and save_as_new_case) else tok["pattern_id"]
            new_revision = 1 if target_pattern_id != tok["pattern_id"] else expected_revision + 1
            self._conn.execute(
                """INSERT INTO pattern_revision
                   (pattern_id, revision, tenant, project, parent_revision, rule_revision, plan_id,
                    grid_nm, status, boxes_json, branch_json, intent, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    target_pattern_id, new_revision, actor.tenant, actor.project,
                    expected_revision, latest["rule_revision"], latest["plan_id"], latest["grid_nm"],
                    "CANDIDATE" if save_as_new_case and payload["branchChanged"] else "ACTIVE",
                    json.dumps(payload["newBoxes"]), json.dumps(payload["newBranch"]),
                    payload["newIntent"], actor.user, now,
                ),
            )
            self._conn.execute("UPDATE preview_token SET consumed = 1 WHERE token = ?", (preview_id,))
            self._conn.execute(
                """INSERT INTO feedback_event
                   (feedback_id, tenant, project, actor_user, pattern_id, base_revision, result_revision,
                    kind, diff_json, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'APPLIED', ?)""",
                (
                    uuid.uuid4().hex, actor.tenant, actor.project, actor.user,
                    target_pattern_id, expected_revision, new_revision,
                    "NEW_CASE_FROM_EDIT" if save_as_new_case and payload["branchChanged"] else "GEOMETRY_EDIT",
                    json.dumps({"op": payload["op"], "branchChanged": payload["branchChanged"]}),
                    now,
                ),
            )
            response = {
                "patternId": target_pattern_id,
                "revision": new_revision,
                "branch": payload["newBranch"],
                "intent": payload["newIntent"],
                "savedAsNewCase": bool(save_as_new_case and payload["branchChanged"]),
            }
            self._conn.execute(
                """INSERT INTO idempotency_record
                   (tenant, project, actor_user, idempotency_key, request_sha256, response_json)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (actor.tenant, actor.project, actor.user, idempotency_key, req_hash, json.dumps(response)),
            )
            self._conn.execute("COMMIT")
            return response
        except FeedbackError:
            raise
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def attach_drc_result(self, actor: ActorContext, pattern_id: str, revision: int, result: dict) -> dict:
        """Bind a DRC result strictly to its exact pattern revision (late v3 never touches v4)."""
        self._require_pattern_row(actor, pattern_id, revision)
        self._conn.execute(
            "UPDATE pattern_revision SET drc_result_json = ? WHERE pattern_id = ? AND revision = ?",
            (json.dumps(result), pattern_id, revision),
        )
        return {"patternId": pattern_id, "revision": revision, "drcResult": result}

    def record_rule_dispute(self, actor: ActorContext, pattern_id: str, revision: int, summary: str) -> dict:
        """Record a semantic rule dispute routed to IR review; NEVER modifies memory policies."""
        self._require_pattern_row(actor, pattern_id, revision)
        fid = uuid.uuid4().hex
        self._conn.execute(
            """INSERT INTO feedback_event
               (feedback_id, tenant, project, actor_user, pattern_id, base_revision, result_revision,
                kind, diff_json, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, NULL, 'RULE_DISPUTE', ?, 'REVIEW_REQUIRED', ?)""",
            (fid, actor.tenant, actor.project, actor.user, pattern_id, revision, json.dumps({"summary": summary}), time.time()),
        )
        return {"feedbackId": fid, "kind": "RULE_DISPUTE", "status": "REVIEW_REQUIRED"}

    # ── Personal Display Preferences & Governed Memory Policies ───────────────────────

    def set_display_preference(self, actor: ActorContext, key: str, value: str) -> dict:
        if key != "good_side" or value not in ("left", "right"):
            raise FeedbackError("INVALID_PREFERENCE")
        policy_id = f"pref:{actor.user}:{key}"
        row = self._conn.execute(
            "SELECT MAX(version) AS v FROM memory_policy WHERE policy_id = ?", (policy_id,)
        ).fetchone()
        version = (row["v"] or 0) + 1
        action = {key: value}
        match = {"kind": "display"}
        digest = _digest({"match": match, "action": action, "require": []})
        self._conn.execute(
            "UPDATE memory_policy SET status = 'revoked' WHERE policy_id = ? AND status = 'active'",
            (policy_id,),
        )
        self._conn.execute(
            """INSERT INTO memory_policy
               (policy_id, version, scope, kind, tenant, project, owner_user,
                match_json, action_json, require_json, content_sha256, status, updated_at)
               VALUES (?, ?, 'personal', 'display_preference', ?, ?, ?, ?, ?, '[]', ?, 'active', ?)""",
            (policy_id, version, actor.tenant, actor.project, actor.user,
             json.dumps(match), json.dumps(action), digest, time.time()),
        )
        return {"policyId": policy_id, "version": version, "scope": "personal", "action": action, "status": "active"}

    def get_display_preference(self, actor: ActorContext, key: str, default: str = "left") -> str:
        policy_id = f"pref:{actor.user}:{key}"
        row = self._conn.execute(
            """SELECT action_json FROM memory_policy
               WHERE policy_id = ? AND tenant = ? AND project = ? AND owner_user = ?
                 AND scope = 'personal' AND status = 'active'
               ORDER BY version DESC LIMIT 1""",
            (policy_id, actor.tenant, actor.project, actor.user),
        ).fetchone()
        if row is None:
            return default
        return json.loads(row["action_json"]).get(key, default)

    def propose_policy(
        self,
        actor: ActorContext,
        policy_id: str,
        scope: str,
        match: dict,
        action: dict,
        require: list[str],
    ) -> dict:
        if scope not in ("personal", "team"):
            raise FeedbackError("INVALID_SCOPE")
        row = self._conn.execute(
            "SELECT MAX(version) AS v FROM memory_policy WHERE policy_id = ?", (policy_id,)
        ).fetchone()
        version = (row["v"] or 0) + 1
        digest = _digest({"match": match, "action": action, "require": require})
        self._conn.execute(
            """INSERT INTO memory_policy
               (policy_id, version, scope, kind, tenant, project, owner_user,
                match_json, action_json, require_json, content_sha256, status, updated_at)
               VALUES (?, ?, ?, 'extra_case', ?, ?, ?, ?, ?, ?, ?, 'candidate', ?)""",
            (policy_id, version, scope, actor.tenant, actor.project, actor.user,
             json.dumps(match), json.dumps(action), json.dumps(require), digest, time.time()),
        )
        return {"policyId": policy_id, "version": version, "scope": scope, "contentSha256": digest, "status": "candidate"}

    def confirm_personal_policy(self, actor: ActorContext, policy_id: str, version: int) -> dict:
        row = self._conn.execute(
            "SELECT * FROM memory_policy WHERE policy_id = ? AND version = ?", (policy_id, version)
        ).fetchone()
        if row is None or row["tenant"] != actor.tenant or row["project"] != actor.project or row["owner_user"] != actor.user:
            raise FeedbackError("FORBIDDEN")
        if row["scope"] != "personal":
            raise FeedbackError("REQUIRES_MAINTAINER_APPROVAL")
        self._conn.execute(
            "UPDATE memory_policy SET status = 'active', updated_at = ? WHERE policy_id = ? AND version = ?",
            (time.time(), policy_id, version),
        )
        return {"policyId": policy_id, "version": version, "status": "active"}

    def approve_team_policy(
        self,
        actor: ActorContext,
        policy_id: str,
        version: int,
        expected_sha256: str,
    ) -> dict:
        if actor.role != "maintainer":
            raise FeedbackError("FORBIDDEN")
        row = self._conn.execute(
            "SELECT * FROM memory_policy WHERE policy_id = ? AND version = ?", (policy_id, version)
        ).fetchone()
        if row is None or row["tenant"] != actor.tenant or row["project"] != actor.project:
            raise FeedbackError("FORBIDDEN")
        if row["content_sha256"] != expected_sha256:
            raise FeedbackError("APPROVAL_DIGEST_MISMATCH")
        self._conn.execute(
            """INSERT INTO approval
               (approval_id, policy_id, policy_version, content_sha256, approver_user, approver_role, decision, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'APPROVED', ?)""",
            (uuid.uuid4().hex, policy_id, version, expected_sha256, actor.user, actor.role, time.time()),
        )
        self._conn.execute(
            "UPDATE memory_policy SET status = 'active', updated_at = ? WHERE policy_id = ? AND version = ?",
            (time.time(), policy_id, version),
        )
        return {"policyId": policy_id, "version": version, "status": "active"}

    def revoke_policy(self, actor: ActorContext, policy_id: str, expected_version: int) -> dict:
        row = self._conn.execute(
            "SELECT * FROM memory_policy WHERE policy_id = ? AND version = ?", (policy_id, expected_version)
        ).fetchone()
        if row is None or row["tenant"] != actor.tenant or row["project"] != actor.project:
            raise FeedbackError("FORBIDDEN")
        if row["scope"] == "personal" and row["owner_user"] != actor.user:
            raise FeedbackError("FORBIDDEN")
        if row["scope"] == "team" and actor.role != "maintainer":
            raise FeedbackError("FORBIDDEN")
        self._conn.execute(
            "UPDATE memory_policy SET status = 'revoked', updated_at = ? WHERE policy_id = ? AND version = ?",
            (time.time(), policy_id, expected_version),
        )
        return {"policyId": policy_id, "version": expected_version, "status": "revoked"}

    def list_policies(self, actor: ActorContext, *, include_revoked: bool = False) -> list[dict]:
        # Permission filter runs inside SQL BEFORE any rows leave storage.
        status_clause = "" if include_revoked else "AND status = 'active'"
        rows = self._conn.execute(
            f"""SELECT * FROM memory_policy
                WHERE tenant = ? AND project = ?
                  AND (scope = 'team' OR owner_user = ?)
                  {status_clause}
                ORDER BY policy_id, version""",
            (actor.tenant, actor.project, actor.user),
        ).fetchall()
        return [
            {
                "policyId": r["policy_id"],
                "version": r["version"],
                "scope": r["scope"],
                "kind": r["kind"],
                "owner": r["owner_user"],
                "match": json.loads(r["match_json"]),
                "action": json.loads(r["action_json"]),
                "status": r["status"],
            }
            for r in rows
        ]

    def apply_policies(
        self,
        actor: ActorContext,
        job_id: str,
        rule_revision: str,
        template_version: int,
        base_case: dict,
        evaluator,
        grid_nm: int,
    ) -> dict:
        """Apply authorized extra_case policies; skip mismatches and log every decision."""
        policies = [p for p in self.list_policies(actor) if p["kind"] == "extra_case"]
        extras = []
        logs = []
        for pol in policies:
            match = pol["match"]
            if match.get("ruleRevision") != rule_revision or match.get("templateVersion") != template_version:
                reason = "VERSION_MISMATCH"
                self._conn.execute(
                    "INSERT INTO application_log (job_id, policy_id, policy_version, adopted, reason, result_revision, created_at) VALUES (?, ?, ?, 0, ?, NULL, ?)",
                    (job_id, pol["policyId"], pol["version"], reason, time.time()),
                )
                logs.append({"policyId": pol["policyId"], "adopted": False, "reason": reason})
                continue
            candidate_boxes = _apply_edit(base_case["boxes"], pol["action"], grid_nm)
            verdict = evaluator(candidate_boxes)
            if verdict["branch"] != base_case["branch"]:
                reason = "PRECONDITION_BRANCH_CHANGED"
                self._conn.execute(
                    "INSERT INTO application_log (job_id, policy_id, policy_version, adopted, reason, result_revision, created_at) VALUES (?, ?, ?, 0, ?, NULL, ?)",
                    (job_id, pol["policyId"], pol["version"], reason, time.time()),
                )
                logs.append({"policyId": pol["policyId"], "adopted": False, "reason": reason})
                continue
            extras.append({"policyId": pol["policyId"], "boxes": candidate_boxes, **verdict})
            self._conn.execute(
                "INSERT INTO application_log (job_id, policy_id, policy_version, adopted, reason, result_revision, created_at) VALUES (?, ?, ?, 1, 'APPLIED', NULL, ?)",
                (job_id, pol["policyId"], pol["version"], time.time()),
            )
            logs.append({"policyId": pol["policyId"], "adopted": True, "reason": "APPLIED"})
        return {"jobId": job_id, "extras": extras, "logs": logs}
