"""通知内容仅首次持久化；网络前后事实在独立追加表中保存。"""

from packages.core_v3.monitoring.models import MonitorModel, uuid_text
from packages.core_v3.monitoring.notification_channels import ChannelReply
from packages.core_v3.monitoring.notification_config import NotificationProfile
from packages.core_v3.monitoring.notification_delivery import verify_notification_receipt
from packages.core_v3.monitoring.notification_facts import append_fact, check_profile, read_facts
from packages.core_v3.monitoring.notification_models import NotificationFact, NotificationIntent
from packages.core_v3.monitoring.notification_payload import build_notification
from packages.core_v3.monitoring.notification_receipts import archive_reply, verify_receipt
from packages.core_v3.monitoring.notification_schema import SCHEMA_STATEMENTS
from packages.core_v3.monitoring.outbox import insert_event, stamp
from packages.core_v3.monitoring.persistence import connection, decoded, encoded, invalid, mismatch
from packages.core_v3.monitoring.records import ActionEvent
from packages.core_v3.monitoring.storage import MonitorStore


class NotificationStore:
    def __init__(self, monitors: MonitorStore, *, pc_origin: str | None = None):
        self.monitors, self.db_path, self.pc_origin = monitors, monitors.db_path, pc_origin
        with connection(self.db_path, write=True) as db:
            for statement in SCHEMA_STATEMENTS:
                db.execute(statement)

    def prepare(self, action_id: str) -> NotificationIntent:
        built = build_notification(
            self.monitors, action_id, prepared_at=self.monitors.clock(), pc_origin=self.pc_origin
        )
        with connection(self.db_path, write=True) as db:
            row = db.execute(
                "SELECT * FROM notification_intents WHERE action_id=?", (action_id,)
            ).fetchone()
            if row is not None:
                old = decoded(NotificationIntent, row)
                if old.payload != built.payload:
                    raise mismatch("notification_intent_conflict")
                return old
            raw, hashed = encoded(built)
            db.execute(
                "INSERT INTO notification_intents VALUES (?,?,?,?)",
                (built.notification_id, action_id, raw, hashed),
            )
            append_fact(db, built, "prepared", built.prepared_at)
        return built

    def facts(self, notification_id: str) -> tuple[NotificationFact, ...]:
        with connection(self.db_path) as db:
            return read_facts(db, notification_id)

    def _persisted(self, intent: NotificationIntent) -> None:
        intent = NotificationIntent.model_validate(
            intent.model_dump(mode="python", warnings="error")
        )
        if self.get(intent.notification_id) != intent:
            raise mismatch("notification_intent_not_persisted")

    def get(self, notification_id: str) -> NotificationIntent | None:
        with connection(self.db_path) as db:
            row = db.execute(
                "SELECT * FROM notification_intents WHERE notification_id=?",
                (uuid_text(notification_id),),
            ).fetchone()
            if row is None:
                return None
            value = decoded(NotificationIntent, row)
            if (
                value.notification_id != notification_id
                or value.action.action_id != row["action_id"]
            ):
                raise mismatch("notification_identity_mismatch")
            return value

    def block(
        self, intent: NotificationIntent, profile: NotificationProfile | None, reason: str
    ) -> NotificationFact:
        self._persisted(intent)
        with connection(self.db_path, write=True) as db:
            facts = read_facts(db, intent.notification_id)
            if not facts or facts[-1].state not in ("prepared", "blocked_config"):
                raise invalid("notification_already_armed")
            if profile is not None:
                check_profile(intent, profile, facts)
            if facts[-1].state == "blocked_config" and facts[-1].reason == reason:
                return facts[-1]
            return append_fact(
                db, intent, "blocked_config", self.monitors.clock(), profile=profile, reason=reason
            )

    def arm(
        self, intent: NotificationIntent, profile: NotificationProfile, owner: str
    ) -> NotificationFact:
        self._persisted(intent)
        uuid_text(owner)
        profile = NotificationProfile.model_validate(
            profile.model_dump(mode="python", warnings="error")
        )
        with connection(self.db_path, write=True) as db:
            facts = read_facts(db, intent.notification_id)
            if not facts or facts[-1].state not in ("prepared", "blocked_config"):
                raise invalid("notification_already_armed")
            check_profile(intent, profile, facts)
            row = db.execute(
                "SELECT * FROM monitor_outbox_events WHERE action_id=? "
                "ORDER BY sequence DESC LIMIT 1",
                (intent.action.action_id,),
            ).fetchone()
            if row is None:
                raise mismatch("notification_action_history_missing")
            action = decoded(ActionEvent, row)
            if action.state != "pending":
                raise invalid("notification_outbox_already_armed")
            now = MonitorModel.utc_clock(self.monitors.clock())
            if now < action.recorded_at:
                raise invalid("notification_clock_regressed")
            fact = append_fact(db, intent, "armed", now, profile=profile, owner=owner)
            insert_event(
                db,
                {
                    "action_id": intent.action.action_id,
                    "sequence": action.sequence + 1,
                    "state": "armed",
                    "owner": owner,
                    "recorded_at": stamp(now),
                    "reason": None,
                    "receipt_sha256": None,
                    "previous_hash": action.entry_hash,
                },
            )
            return fact

    def record_reply(
        self,
        intent: NotificationIntent,
        profile: NotificationProfile,
        reply: ChannelReply,
        *,
        destination: str,
        secrets: tuple[str, ...] = (),
    ) -> NotificationFact:
        self._persisted(intent)
        facts = self.facts(intent.notification_id)
        check_profile(intent, profile, facts)
        if not facts or facts[-1].state != "armed" or reply.observed_at < facts[-1].observed_at:
            raise invalid("notification_reply_without_armed_intent")
        result, ref = archive_reply(
            self.monitors.artifacts,
            intent,
            profile,
            reply,
            now=self.monitors.clock(),
            destination=destination,
            secrets=secrets,
        )
        verify_receipt(self.monitors.artifacts, intent, ref)
        with connection(self.db_path, write=True) as db:
            current = read_facts(db, intent.notification_id)
            if current[-1] != facts[-1]:
                raise invalid("notification_reply_cas_conflict")
            return append_fact(
                db,
                intent,
                result.state,
                self.monitors.clock(),
                profile=profile,
                owner=facts[-1].owner,
                reason=result.reason,
                receipt=ref,
            )

    def settle(self, intent: NotificationIntent, fact: NotificationFact) -> None:
        self._persisted(intent)
        if fact not in self.facts(intent.notification_id):
            raise mismatch("notification_fact_not_persisted")
        if fact.receipt is None:
            raise invalid("notification_receipt_missing")
        receipt = verify_notification_receipt(self.monitors.artifacts, intent, fact.receipt)
        if receipt.state != fact.state or receipt.profile.sha256 != fact.profile_sha256:
            raise mismatch("notification_receipt_fact_mismatch")
        action = self.monitors.action_events(intent.action.action_id)[-1]
        if action.state != "armed":
            return
        state = (
            "acknowledged"
            if fact.state in ("receiver_confirmed", "transport_accepted")
            else "failed"
            if fact.state == "failed"
            else "unknown"
        )
        self.monitors.append_action_event(
            intent.action.action_id,
            expected_seq=action.sequence,
            state=state,
            owner=action.owner,
            reason=fact.reason,
            receipt_sha256=fact.receipt.content_sha256,
        )

    def delivered(self, notification_id: str) -> bool:
        intent = self.get(notification_id)
        if intent is None:
            return False
        for fact in self.facts(notification_id):
            if fact.state == "receiver_confirmed" and fact.receipt is not None:
                receipt = verify_notification_receipt(self.monitors.artifacts, intent, fact.receipt)
                if receipt.state != fact.state or receipt.profile.sha256 != fact.profile_sha256:
                    raise mismatch("notification_delivery_fact_mismatch")
                return True
        return False
