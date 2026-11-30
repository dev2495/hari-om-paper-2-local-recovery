import uuid
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Table, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from .database import Base


user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
)

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", UUID(as_uuid=True), ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)

user_allowed_plants = Table(
    "user_allowed_plants",
    Base.metadata,
    Column("user_id", UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("plant_id", UUID(as_uuid=True), ForeignKey("plants.id", ondelete="CASCADE"), primary_key=True),
)


class Plant(Base):
    __tablename__ = "plants"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(50), nullable=False, unique=True)
    name = Column(String(200), nullable=False)
    address = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    legal_name = Column(String(200), nullable=True)
    gstin = Column(String(32), nullable=True)
    # Heading printed on reel / coil labels (owner decision 6, 1 Nov 2026), e.g. "AMIGO INDUSTRIES UNIT II".
    # Blank means the legal name (else the plant name) is used.
    label_heading = Column(String(200), nullable=True)

    users = relationship("User", back_populates="plant")
    allowed_users = relationship("User", secondary=user_allowed_plants, back_populates="allowed_plants")


class Permission(Base):
    __tablename__ = "permissions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False, unique=True)

    roles = relationship("Role", secondary=role_permissions, back_populates="permissions")


class Role(Base):
    __tablename__ = "roles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False, unique=True)

    permissions = relationship("Permission", secondary=role_permissions, back_populates="roles")
    users = relationship("User", secondary=user_roles, back_populates="roles")


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False)
    email = Column(String, nullable=False, unique=True, index=True)
    plant_id = Column(UUID(as_uuid=True), ForeignKey("plants.id"), nullable=True, index=True)
    hashed_password = Column(String, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=True, default=datetime.utcnow)
    is_owner_all_plants = Column(Boolean, nullable=False, default=False)
    # 10-digit Indian mobile (30 Nov 2026, optional): the gate's "Call <host>" button.
    mobile = Column(String(10), nullable=True)

    plant = relationship("Plant", back_populates="users")
    roles = relationship("Role", secondary=user_roles, back_populates="users")
    allowed_plants = relationship("Plant", secondary=user_allowed_plants, back_populates="allowed_users")


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type = Column(String(80), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    message = Column(Text, nullable=False)
    href = Column(String(255), nullable=True)
    role_context = Column(String(80), nullable=True)
    payload = Column(Text, nullable=True)
    plant_id = Column(String(64), nullable=True, index=True)
    event_id = Column(String(120), nullable=True, index=True)
    delivery_status = Column(String(30), nullable=False, default="DELIVERED")
    delivered_at = Column(DateTime, nullable=True)
    is_read = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    user = relationship("User", foreign_keys=[user_id])
    actor_user = relationship("User", foreign_keys=[actor_user_id])
    delivery_logs = relationship("NotificationDeliveryLog", back_populates="notification")


class NotificationDeliveryLog(Base):
    """Durable in-app delivery evidence. External email is an optional adapter, not required."""

    __tablename__ = "notification_delivery_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    notification_id = Column(UUID(as_uuid=True), ForeignKey("notifications.id", ondelete="CASCADE"), nullable=True, index=True)
    event_id = Column(String(120), nullable=True, index=True)
    event_type = Column(String(80), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    plant_id = Column(String(64), nullable=True, index=True)
    channel = Column(String(40), nullable=False, default="in_app")
    status = Column(String(30), nullable=False, default="DELIVERED")
    role_context = Column(String(80), nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    notification = relationship("Notification", back_populates="delivery_logs")
    user = relationship("User", foreign_keys=[user_id])


class AuditEvent(Base):
    """Structured audit log — replaces the synthesised audit-center streams.

    Anything that wants to be trace-able (logins, mutations, permission grants,
    plant-scope changes, role assignments, config flips) writes a row here.
    """
    __tablename__ = "audit_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    occurred_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    plant_id = Column(String(64), nullable=True, index=True)
    actor_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_email = Column(String(200), nullable=True)
    actor_role = Column(String(80), nullable=True)
    event_type = Column(String(120), nullable=False, index=True)
    entity_type = Column(String(80), nullable=True, index=True)
    entity_id = Column(String(200), nullable=True, index=True)
    summary = Column(Text, nullable=True)
    payload = Column(Text, nullable=True)
    ip = Column(String(64), nullable=True)
    user_agent = Column(String(255), nullable=True)
    source_service = Column(String(60), nullable=True)

    actor_user = relationship("User", foreign_keys=[actor_user_id])


class PushSubscription(Base):
    """A browser or installed app that allowed phone alerts (web push, 30 Nov 2026). One row per device
    endpoint; a user may have several (phone, office PC). Removed when the push service says it is gone."""

    __tablename__ = "push_subscriptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = Column(Text, nullable=False, unique=True)
    p256dh = Column(String(200), nullable=False)
    auth = Column(String(100), nullable=False)
    user_agent = Column(String(255), nullable=True)
    device_label = Column(String(80), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_seen_at = Column(DateTime, nullable=True)
    last_sent_at = Column(DateTime, nullable=True)
    failures = Column(Integer, nullable=False, default=0)


class WebPushKey(Base):
    """The VAPID key pair, made once by the service and kept here (env WEB_PUSH_VAPID_PUBLIC_KEY /
    WEB_PUSH_VAPID_PRIVATE_KEY override it). Changing the pair makes every device allow alerts again."""

    __tablename__ = "web_push_keys"

    id = Column(Integer, primary_key=True)
    public_key = Column(String(200), nullable=False)
    private_key = Column(String(200), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
