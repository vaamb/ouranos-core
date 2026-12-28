from __future__ import annotations

from datetime import datetime, timedelta, timezone
import enum
from enum import IntEnum, IntFlag, StrEnum
from hashlib import sha256
import re
import secrets
import typing as t
from typing import Optional, Self, Sequence, TypedDict
from uuid import uuid4

from anyio import Path as ioPath
from anyio.to_thread import run_sync
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
import humanize
import sqlalchemy as sa
from sqlalchemy import (
    and_, delete, insert, or_, Select, select, UnaryExpression,
    UniqueConstraint, update)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncAttrs, AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

import gaia_validators as gv
from gaia_validators import MISSING, safe_enum_from_name

from ouranos import current_app
from ouranos.core.config import consts
from ouranos.core.database.models import caches
from ouranos.core.database.models.abc import (
    Base, UpsertCRUDMixin, lookup_keys_type, on_conflict_opt, query_keys_type, ToDictMixin, ArchivableMixin)
from ouranos.core.database.models.caching import CachedCRUDMixin
from ouranos.core.database.models.types import SQLIntEnum, UtcDateTime
from ouranos.core.database.models.utils import paginate
from ouranos.core.email import send_gaia_templated_email
from ouranos.core.utils import (
    decode_image, downscale_image, encode_image, get_image_type, humanize_list,
    ImageType, slugify, Tokenizer, utc_now_second)


argon2_hasher = PasswordHasher()

# A dummy hash to validate for anonymous users to protect against timing enumeration
_DUMMY_HASH = argon2_hasher.hash(secrets.token_hex(32))


class _UnfilledCls:
    pass


_Unfilled = _UnfilledCls()


# ---------------------------------------------------------------------------
#   Users-related models, located in db_users
# ---------------------------------------------------------------------------
class Permission(IntFlag):
    VIEW = 1
    EDIT = 2
    OPERATE = 4
    ADMIN = 8


class RoleName(StrEnum):
    User = enum.auto()
    Operator = enum.auto()
    Administrator = enum.auto()
    Default = User


roles_definition: dict[RoleName, Permission] = {
    RoleName.User: Permission.VIEW | Permission.EDIT,
    RoleName.Operator: Permission.VIEW | Permission.EDIT | Permission.OPERATE,
    RoleName.Administrator: Permission.VIEW | Permission.EDIT |
                            Permission.OPERATE | Permission.ADMIN,
}


class Role(Base):
    __tablename__ = "roles"
    __bind_key__ = "app"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[RoleName] = mapped_column(unique=True)
    default: Mapped[bool] = mapped_column(default=False, index=True)
    permissions: Mapped[int] = mapped_column()

    # relationship
    users: Mapped[list["User"]] = relationship(back_populates="role")

    def __init__(self, **kwargs):
        super(Role, self).__init__(**kwargs)
        if self.permissions is None:
            self.permissions = 0

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            role_name: RoleName,
    ) -> Self | None:
        stmt = select(cls).where(cls.name == role_name)
        result = await session.execute(stmt)
        return result.scalars().one_or_none()

    @classmethod
    async def get_default(cls, session: AsyncSession) -> Self:
        stmt = select(cls).where(cls.default == True)
        result = await session.execute(stmt)
        return result.scalars().one()

    @classmethod
    async def insert_roles(cls, session: AsyncSession) -> None:
        stmt = select(cls)
        result = await session.execute(stmt)
        roles_in_db: Sequence[Self] = result.scalars().all()
        roles = {role.name: role for role in roles_in_db}
        for name, permission in roles_definition.items():
            role = roles.get(name)
            if role is None:
                role = cls(name=name)
            role.reset_permissions()
            role.add_permission(permission)
            role.default = (role.name == RoleName.Default)
            session.add(role)

    def has_permission(self, perm: Permission) -> bool:
        return self.permissions & perm.value == perm.value

    def add_permission(self, perm: Permission) -> None:
        if not self.has_permission(perm):
            self.permissions += perm.value

    def remove_permission(self, perm: Permission) -> None:
        if self.has_permission(perm):
            self.permissions -= perm.value

    def reset_permissions(self) -> None:
        self.permissions = 0

    def __repr__(self) -> str:
        return f"<Role({self.name})>"


class UserMixin(ToDictMixin):
    id: int
    # Read-only for type checking, as `User` and `AnonymousUser` narrow them
    if t.TYPE_CHECKING:
        @property
        def username(self) -> str | None: ...

        @property
        def role(self) -> Role | None: ...

    firstname: str | None
    lastname: str | None
    active: bool

    @property
    def is_confirmed(self) -> bool:
        raise NotImplementedError

    @property
    def is_authenticated(self) -> bool:
        raise NotImplementedError

    @property
    def is_anonymous(self) -> bool:
        raise NotImplementedError

    def get_id(self) -> int:
        try:
            return self.id
        except AttributeError:
            raise NotImplementedError("No `id` attribute - override `get_id`")

    def can(self, perm: Permission) -> bool:
        return self.role is not None and self.role.has_permission(perm)

    def check_password(self, password: str) -> bool:
        raise NotImplementedError


class AnonymousUser(UserMixin):
    id: None = None  # ty: ignore[incompatible-attribute-override]
    username: str | None = None
    role: None = None
    firstname: str | None = None
    lastname: str | None = None
    active = False

    @property
    def is_confirmed(self) -> bool:
        return False

    @property
    def is_authenticated(self) -> bool:
        return False

    @property
    def is_anonymous(self) -> bool:
        return True

    def check_password(self, password: str) -> bool:
        try:
            argon2_hasher.verify(_DUMMY_HASH, password)
        except VerificationError:
            pass
        return False


anonymous_user = AnonymousUser()


class AssociationUserRecap(Base, UpsertCRUDMixin):
    __tablename__ = "association_user_recap"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint("user_uid", "channel_id", name="uq_user_uid_channel_id"),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    user_uid: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("users.id"))
    channel_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("communication_channels.id"))


class UserTokenInfoDict(TypedDict):
    username: str | None
    firstname: str | None
    lastname: str | None
    role: str | RoleName | None
    email: str | None


class User(Base, UserMixin):
    __tablename__ = "users"
    __bind_key__ = "app"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(sa.String(64), index=True, unique=True)
    email: Mapped[str] = mapped_column(sa.String(64), index=True, unique=True)
    password_hash: Mapped[Optional[str]] = mapped_column(sa.String(128))
    role_id: Mapped[int] = mapped_column(sa.ForeignKey("roles.id"))

    # User account info fields
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=func.current_timestamp(), server_default=func.current_timestamp())
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)
    # sessions token are truncated to the second
    sessions_valid_from: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utc_now_second, server_default=func.current_timestamp())

    # User information fields
    firstname: Mapped[Optional[str]] = mapped_column(sa.String(64))
    lastname: Mapped[Optional[str]] = mapped_column(sa.String(64))
    last_seen: Mapped[datetime] = mapped_column(
        UtcDateTime, default=func.current_timestamp(), server_default=func.current_timestamp(),
        onupdate=func.current_timestamp())

    # User notifications / services fields
    daily_recap: Mapped[bool] = mapped_column(default=False)
    telegram_id: Mapped[Optional[int]] = mapped_column(unique=True)

    # relationship
    role: Mapped["Role"] = relationship(back_populates="users", lazy="selectin")
    recap_channels: Mapped[list["CommunicationChannel"]] = relationship(
        back_populates="users", secondary=AssociationUserRecap.__table__)
    calendar: Mapped[list["CalendarEvent"]] = relationship(back_populates="user")

    # ---------------------------------------------------------------------------
    #   Methods to override the Mixin default
    # ---------------------------------------------------------------------------
    def __repr__(self):
        return f"<User({self.username}, role={self.role.name})>"

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed_at is not None

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    @property
    def permissions(self) -> int:
        return self.role.permissions

    @property
    def role_name(self) -> RoleName:
        return self.role.name

    def check_password(self, password: str) -> bool:
        if self.password_hash is None:
            try:
                argon2_hasher.verify(_DUMMY_HASH, password)
            except VerificationError:
                pass
            return False
        try:
            return argon2_hasher.verify(self.password_hash, password)
        except VerificationError:
            return False

    # ---------------------------------------------------------------------------
    #   Tokens creation
    # ---------------------------------------------------------------------------
    @classmethod
    async def create_invitation_token(
            cls,
            session: AsyncSession,
            user_info: dict | None = None,
            expiration_delay: int = consts.REGISTRATION_TOKEN_VALIDITY,
    ) -> str:
        user_info = user_info or {}
        role_name: str | RoleName | None = user_info.get("role")
        # Compute the expected role
        role = await cls._compute_expected_role(
            session, role_name=role_name, email=user_info.get("email"))
        # Get the default role
        default_role = await Role.get_default(session)
        # Create the validated dict, specify the role only if it is not the
        #  default one
        validated_user_info: UserTokenInfoDict = {
            "username": user_info.get("username"),
            "firstname": user_info.get("firstname"),
            "lastname": user_info.get("lastname"),
            "email": user_info.get("email"),
            "role": role.name.name if role.name != default_role.name else None,
        }
        # Create the token
        expiration_delay = expiration_delay or consts.REGISTRATION_TOKEN_VALIDITY
        token = Tokenizer.create_token(
            subject=consts.TOKEN_SUBS.REGISTRATION.value,
            expiration_delay=expiration_delay,
            other_claims=validated_user_info,  #ty: ignore[invalid-argument-type]
        )
        return token

    async def create_confirmation_token(
            self,
            expiration_delay: int = consts.REGISTRATION_TOKEN_VALIDITY,
    ) -> str:
        if self.confirmed_at is not None:
            raise ValueError("User is already confirmed")
        return Tokenizer.create_token(
            subject=consts.TOKEN_SUBS.CONFIRMATION.value,
            expiration_delay=expiration_delay,
            other_claims={"user_id": self.id},
        )

    async def create_password_reset_token(
            self,
            expiration_delay: int = consts.PASSWORD_RESET_TOKEN_VALIDITY,
    ) -> str:
        if self.confirmed_at is None:
            raise ValueError("User is not confirmed")
        return Tokenizer.create_token(
            subject=consts.TOKEN_SUBS.RESET_PASSWORD.value,
            expiration_delay=expiration_delay,
            other_claims={"user_id": self.id},
        )

    # ---------------------------------------------------------------------------
    #   Sending email
    # ---------------------------------------------------------------------------
    @classmethod
    async def send_invitation_email(
            cls,
            session: AsyncSession,
            user_info: dict | None = None,  # UserTokenInfoDict
            email: str | None = None,
            token: str | None = None,
            expiration_delay: int = consts.REGISTRATION_TOKEN_VALIDITY,
    ) -> None:
        # Check for service
        email_service = await Service.get(session, name=ServiceName.email)
        assert email_service is not None
        if not email_service.status:
            raise RuntimeError("The email service is not enabled")
        # Check we have the required data
        user_info = user_info or {}
        email = email or user_info.get("email")
        if not email:
            raise ValueError(
                "Email should be defined either as a parameter or in `user_info`"
            )
        user = await User.get_by(session, email=email)
        if user is not None:
            raise ValueError("The email address is already used by another user")
        username = user_info.get("username")
        if username is not None:
            user = await User.get_by(session, username=username)
            if user is not None:
                raise ValueError("The username is already taken by another user")
        user_info["email"] = email  # Be consistent
        url = current_app.config.get("FRONTEND_URL", None)
        if not url:
            raise RuntimeError("Frontend URL is not configured")
        # Actual logic
        token = token or await cls.create_invitation_token(
            session, user_info=user_info, expiration_delay=expiration_delay)
        await send_gaia_templated_email(
            "invitation",
            subject="Invitation to Gaia",
            recipients=[email],
            frontend_address=url,
            token=token,
            expiration_delay=humanize.time.precisedelta(
                timedelta(seconds=expiration_delay), minimum_unit="hours",
                format="%0.0f"),
            firstname=user_info.get("firstname"),
        )

    async def send_confirmation_email(
            self,
            session: AsyncSession,
            token: str | None = None,
            expiration_delay: int = consts.REGISTRATION_TOKEN_VALIDITY,
    ) -> None:
        # Check for service
        email_service = await Service.get(session, name=ServiceName.email)
        assert email_service is not None
        if not email_service.status:
            raise RuntimeError("The email service is not enabled")
        # Check we have the required data
        if self.confirmed_at is not None:
            raise ValueError("User is already confirmed")
        url = current_app.config.get("FRONTEND_URL", None)
        if not url:
            raise RuntimeError("Frontend URL is not configured")
        # Actual logic
        token = token or await self.create_confirmation_token(
            expiration_delay=expiration_delay)
        await send_gaia_templated_email(
            "welcome",
            subject="Welcome to Gaia",
            recipients=[self.email],
            frontend_address=url,
            token=token,
            expiration_delay=humanize.time.precisedelta(
                timedelta(seconds=expiration_delay), minimum_unit="hours",
                format="%0.0f"),
            username=self.username,
        )

    async def send_confirmation_ack_email(self) -> None:
        # Actual logic
        url = current_app.config["FRONTEND_URL"]
        if not url:
            raise NotImplementedError("Frontend URL is not configured")
        if self.confirmed_at is None:
            raise ValueError("User is not confirmed")
        await send_gaia_templated_email(
            "confirm_ack",
            subject="Your Gaia account is active",
            recipients=[self.email],
            frontend_address=url,
            username=self.username,
        )

    async def send_reset_password_email(
            self,
            session: AsyncSession,
            token: str | None = None,
            expiration_delay: int = consts.PASSWORD_RESET_TOKEN_VALIDITY,
    ) -> None:
        # Check for service
        email_service = await Service.get(session, name=ServiceName.email)
        assert email_service is not None
        if not email_service.status:
            raise RuntimeError("The email service is not enabled")
        # Check we have the required data
        if self.confirmed_at is None:
            raise ValueError("User is not confirmed")
        url = current_app.config.get("FRONTEND_URL", None)
        if not url:
            raise RuntimeError("Frontend URL is not configured")
        # Actual logic
        token = token or await self.create_password_reset_token(
            expiration_delay=expiration_delay)
        await send_gaia_templated_email(
            "reset_password",
            subject="Reset your password",
            recipients=[self.email],
            frontend_address=url,
            token=token,
            expiration_delay=humanize.time.precisedelta(
                timedelta(seconds=expiration_delay), minimum_unit="hours",
                format="%0.0f"),
            username=self.username,
        )

    async def revoke_session_token(self, session: AsyncSession) -> None:
        await self.update(
            session,
            user_id=self.id,
            # session tokens are truncated to the second
            values={"sessions_valid_from": utc_now_second()},
        )

    # ---------------------------------------------------------------------------
    #   Methods involved in the data processing of user creation and update
    # ---------------------------------------------------------------------------
    @classmethod
    def _validate_email(cls, email_address: str) -> None:
        # Oversimplified but ok
        regex = r"^[\-\w\.]+@([\w\-]+\.)+[\w\-]{2,4}$"
        if re.match(regex, email_address) is None:
            raise ValueError("Wrong email format.")

    @classmethod
    def _validate_password(cls, password: str) -> None:
        # At least one lowercase, one capital letter, one number, one special char,
        #  and no space
        regex = r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[-+_!$&?.,])(?=.{8,})[^ ]+$"
        if re.match(regex, password) is None:
            raise ValueError("Wrong password format.")

    @classmethod
    async def _validate_values_payload(
            cls,
            session: AsyncSession,
            /,
            values: dict,
    ) -> None:
        errors = []
        # Check if the email is valid
        if "email" in values:
            try:
                cls._validate_email(values["email"])
            except ValueError as e:
                errors.extend(e.args)
        # Check if password has the proper format
        if "password" in values:
            try:
                cls._validate_password(values["password"])
            except ValueError as e:
                errors.extend(e.args)
        # Check if some of the info provided are already used
        previous_user: User | None = await cls.get_by(
            session,
            and_or="or",
            username=values.get("username", None),
            email=values.get("email", None),
            telegram_id=values.get("telegram_id", None),
        )
        if previous_user is not None:
            if "username" in values and previous_user.email == values["username"]:
                errors.append("Username already used.")
            if "email" in values and previous_user.email == values["email"]:
                errors.append("Email address already used.")
            if "telegram_id" in values and previous_user.telegram_id == values["telegram_id"]:
                errors.append("Telegram id address already used.")
        if errors:
            raise ValueError(errors)

    @classmethod
    def _generate_password_hash(cls, password: str) -> str:
        if password is None:
            raise ValueError("password cannot be `None`")
        return argon2_hasher.hash(password)

    @classmethod
    async def _compute_expected_role(
            cls,
            session: AsyncSession,
            role_name: RoleName | str | None = None,
            email: str | None = None,
    ) -> Role:
        # Promote to admin if the email address is in the admin mail list
        admins: str | list = current_app.config.get("ADMINS", [])
        if isinstance(admins, str):
            admins = admins.split(",")
        if email is not None and email in admins:
            role = await Role.get(session, role_name=RoleName.Administrator)
            assert role is not None
            return role
        # Try to get the role name
        try:
            role_name = safe_enum_from_name(RoleName, role_name)  # ty: ignore[invalid-argument-type]
        except (TypeError, ValueError):
            # No valid role name, will fall through to the default one
            pass
        else:
            role = await Role.get(session, role_name)
            if role is not None:
                return role
        return await Role.get_default(session)

    @classmethod
    async def _update_values_payload(
            cls,
            session: AsyncSession,
            /,
            values: dict,
    ) -> dict[str, str]:
        password = values.pop("password", None)
        if password is not None:
            values["password_hash"] = cls._generate_password_hash(password)
        role_name = values.pop("role", _Unfilled)
        if role_name is not _Unfilled:
            email = values.get("email", None)
            role = await cls._compute_expected_role(session, role_name, email)
            values["role_id"] = role.id
        return values

    # ---------------------------------------------------------------------------
    #   CRUD methods
    # ---------------------------------------------------------------------------
    @classmethod
    async def create(
            cls,
            session: AsyncSession,
            /,
            values: dict,
    ) -> None:
        # Check we have a username, password and email
        if not (
            "username" in values
            and "password" in values
            and "email" in values
        ):
            raise ValueError(
                "`username`, `password` and `email` need to be passed in the values."
            )
        # Validate the values payload
        await cls._validate_values_payload(session, values)
        # Update the payload values for the password and role_id
        if "role" not in values:
            # If role is None, the default role will be assigned
            values["role"] = None
        values = await cls._update_values_payload(session, values)
        # Create user
        stmt = insert(cls).values(**values)
        await session.execute(stmt)

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            user_id: int,
    ) -> Self | None:
        try:
            return caches.cache_users[user_id]
        except KeyError:
            stmt = (
                select(cls)
                .where(cls.id == user_id)
            )
            result = await session.execute(stmt)
            user = result.scalar_one_or_none()
            if user is None:
                return None
            caches.cache_users[user_id] = user
            session.expunge(user)
            session.expunge(user.role)
            return user

    @classmethod
    async def get_by(
            cls,
            session,
            /,
            and_or: str = "and",
            **lookup_keys: str | int | None,
    ) -> Self | None:
        non_null_lookup_keys = {
            key: value
            for key, value in lookup_keys.items()
            if value is not None
        }
        if not non_null_lookup_keys:
            return None
        if and_or == "and":
            link = and_
        elif and_or == "or":
            link = or_
        else:
            raise ValueError("'and_or' must be either 'and' or 'or'")
        stmt = (
            select(cls)
            .where(
                link(
                    cls.__table__.c[key] == value  # ty: ignore[invalid-argument-type]
                    for key, value in non_null_lookup_keys.items()
                )
            )
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    @classmethod
    async def get_multiple(
            cls,
            session: AsyncSession,
            registration_start_time: datetime | None = None,
            registration_end_time: datetime | None = None,
            confirmed: bool = False,
            active: bool = False,
            page: int = 0,
            per_page: int = 20,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .order_by(cls.username)
        )
        stmt = paginate(stmt, page, per_page)
        if registration_start_time is not None:
            stmt = stmt.where(cls.created_at >= registration_start_time)
        if registration_end_time is not None:
            stmt = stmt.where(cls.created_at <= registration_end_time)
        if confirmed:
            stmt = stmt.where(cls.confirmed_at != None)
        if active:
            stmt = stmt.where(cls.active == True)
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def update(
            cls,
            session: AsyncSession,
            /,
            user_id: int,
            values: dict,
    ) -> None:
        # Validate the values payload
        await cls._validate_values_payload(session, values=values)
        # Update the payload values for the password and role_id
        values = await cls._update_values_payload(session, values=values)
        # Remove user from the cache
        caches.cache_users.pop(user_id, None)
        # Update the user
        stmt = (
            update(cls)
            .where(cls.id == user_id)
            .values(**values)
        )
        await session.execute(stmt)
        caches.cache_users.pop(user_id, None)

    @classmethod
    async def delete(
            cls,
            session: AsyncSession,
            /,
            user_id: int,
    ) -> None:
        # Remove user from the cache
        caches.cache_users.pop(user_id, None)
        # Delete the user
        stmt = (
            update(cls)
            .where(cls.id == user_id)
            .values({
                "active": False,
                # session tokens are truncated to the second
                "sessions_valid_from": utc_now_second(),
            })
        )
        await session.execute(stmt)

    @classmethod
    async def insert_gaia(cls, session: AsyncSession) -> None:
        gaia = await cls.get_by(session, username="Ouranos")
        if gaia is None:
            admin = await Role.get(session, role_name=RoleName.Administrator)
            assert admin is not None
            stmt = (
                insert(cls)
                .values({
                    "username": "Ouranos",
                    "email": "None",
                    "confirmed_at": datetime.now(tz=timezone.utc),
                    "role_id": admin.id,
                })
            )
            await session.execute(stmt)

    # ---------------------------------------------------------------------------
    #   Other methods requiring tokens
    # ---------------------------------------------------------------------------
    @classmethod
    async def confirm(cls, session: AsyncSession, confirmation_token: str) -> None:
        payload = Tokenizer.loads(confirmation_token)
        if payload["sub"] != consts.TOKEN_SUBS.CONFIRMATION.value:
            raise ValueError("Invalid token subject")
        user = await cls.get(session, payload["user_id"])
        if user is None:
            raise ValueError("Invalid token user id")
        if user.confirmed_at is not None:
            raise RuntimeError("User is already confirmed")
        if not user.active:
            raise RuntimeError("User is not active")
        await cls.update(
            session,
            user_id=payload["user_id"],
            values={
                "confirmed_at": datetime.now(tz=timezone.utc),
            }
        )

    @classmethod
    async def reset_password(
            cls,
            session: AsyncSession,
            reset_token: str,
            new_password: str,
    ) -> None:
        payload = Tokenizer.loads(reset_token)
        if payload["sub"] != consts.TOKEN_SUBS.RESET_PASSWORD.value:
            raise ValueError("Invalid token subject")
        user = await cls.get(session, payload["user_id"])
        if user is None:
            raise ValueError("Invalid token user id")
        await cls.update(
            session,
            user_id=payload["user_id"],
            values={
                "password": new_password,
                # session tokens are truncated to the second
                "sessions_valid_from": utc_now_second(),
            },
        )


class ServiceLevel(StrEnum):
    all = "all"
    app = "app"
    ecosystem = "ecosystem"


class ServiceName(StrEnum):
    weather = "weather"
    suntimes = "suntimes"
    calendar = "calendar"
    wiki = "wiki"
    email = "email"
    logging = "logging"


services_definition: dict[ServiceName, tuple[ServiceLevel, bool]] = {
    ServiceName.weather: (ServiceLevel.app, False),
    ServiceName.calendar: (ServiceLevel.app, False),
    ServiceName.wiki: (ServiceLevel.app, False),
    ServiceName.suntimes: (ServiceLevel.ecosystem, False),
    ServiceName.email: (ServiceLevel.app, True),
    ServiceName.logging: (ServiceLevel.app, True),
}


class Service(Base, CachedCRUDMixin):
    __tablename__ = "services"
    __bind_key__ = "app"
    _lookup_keys = ["name"]
    _cache = caches.cache_services

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[ServiceName] = mapped_column(sa.String(length=16), unique=True)
    level: Mapped[ServiceLevel] = mapped_column()
    in_config: Mapped[bool] = mapped_column(default=False)
    status: Mapped[bool] = mapped_column(default=False)

    @classmethod
    async def insert_services(cls, session: AsyncSession) -> None:
        for name, spec in services_definition.items():
            service = await cls.get(session, name=name)
            if service is None:
                await cls.create(
                    session,
                    name=name,
                    values={"level": spec[0], "in_config": spec[1]},
                )
            # Update "in_config" if needed
            elif service.in_config != spec[1]:
                await cls.update(session, name=name, values={"in_config": spec[1]})

    @classmethod
    async def update_config_service_status(cls, session: AsyncSession) -> None:
        async def update_status(service_name: ServiceName, requirements: bool) -> None:
            service = await cls.get(session, name=service_name)
            assert service is not None
            # If the requirements are not met, don't set the status to True
            status = requirements and service.status
            await cls.update(session, name=service_name, values={"status": status})

        await update_status(ServiceName.email, cls._check_email_config_requirements())
        await update_status(ServiceName.logging, cls._check_logging_config_requirements())

    @classmethod
    def _check_requirements(cls, service_name: ServiceName, new_status: bool) -> None:
        if not new_status:
            # No need to check requirements to disable a service
            return
        requirements: bool
        if service_name == ServiceName.email:
            requirements = cls._check_email_config_requirements()
        elif service_name == ServiceName.logging:
            requirements = cls._check_logging_config_requirements()
        else:
            requirements = True
        if not requirements:
            raise ValueError(
                f"Service `{service_name}` is not configured in the config file."
            )

    @classmethod
    def _check_email_config_requirements(cls) -> bool:
        return all((
            current_app.config["FRONTEND_URL"],
            current_app.config["MAIL_USERNAME"],
            current_app.config["MAIL_PASSWORD"],
        ))

    @classmethod
    def _check_logging_config_requirements(cls) -> bool:
        return current_app.config["LOG_TO_DB"]

    @classmethod
    async def update(
            cls,
            session: AsyncSession,
            /,
            values: dict,
            **lookup_keys: lookup_keys_type,
    ) -> None:
        service_name: ServiceName = safe_enum_from_name(ServiceName, lookup_keys["name"])  #ty: ignore[invalid-argument-type]
        cls._check_requirements(service_name, values.get("status", False))
        await super().update(session, values=values, **lookup_keys)

    @classmethod
    async def update_multiple(
            cls,
            session: AsyncSession,
            /,
            values: list[dict],
    ) -> None:
        for value in values:
            if not isinstance(value, dict):
                # A NamedTuple was passed
                value = value._asdict()
            name = value["name"]
            service_name: ServiceName = safe_enum_from_name(ServiceName, name)
            cls._check_requirements(service_name, value.get("status", False))
        await super().update_multiple(session, values=values)


channels_definition = [
    "telegram",
]


class CommunicationChannel(Base):
    __tablename__ = "communication_channels"
    __bind_key__ = "app"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(length=16))
    status: Mapped[bool] = mapped_column(default=False)

    # relationship
    users: Mapped[list[User]] = relationship(
        back_populates="recap_channels", secondary=AssociationUserRecap.__table__)

    @classmethod
    async def get(cls, session: AsyncSession, name: str) -> Self | None:
        stmt = select(cls).where(cls.name == name)
        result = await session.execute(stmt)
        return result.scalar()

    @classmethod
    async def insert_channels(cls, session: AsyncSession):
        for channel in channels_definition:
            channel_in_db = await cls.get(session, channel)
            if channel_in_db is None:
                c = cls(name=channel)
                session.add(c)


class BaseFlashMessage(Base):
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)
    level: Mapped[gv.WarningLevel] = mapped_column(SQLIntEnum(gv.WarningLevel), default=gv.WarningLevel.low)
    title: Mapped[str] = mapped_column(sa.String(length=256))
    description: Mapped[Optional[str]] = mapped_column(sa.String(length=2048))
    created_on: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    inactivated_on: Mapped[Optional[datetime]] = mapped_column(UtcDateTime)

    @property
    def active(self) -> bool:
        return self.inactivated_on is None

    @classmethod
    async def get_lasts(
            cls,
            session: AsyncSession,
            limit: int = 10,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .where(cls.inactivated_on == None)
            .order_by(cls.created_on.desc(), cls.level)
            .limit(limit)
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def inactivate(
            cls,
            session: AsyncSession,
            message_id: int,
    ) -> None:
        stmt = (
            update(cls)
            .where(
                (cls.id == message_id)
                & (cls.inactivated_on == None)  # Make sure we don't inactivate twice
            )
            .values({"inactivated_on": datetime.now(timezone.utc)})
        )
        await session.execute(stmt)


class FlashMessage(BaseFlashMessage, ArchivableMixin):
    __tablename__ = "flash_message"
    __bind_key__ = "app"
    _archive_table = "flash_message_archive"
    _archive_column = "inactivated_on"

    @classmethod
    def get_time_limit(cls) -> int | None:
        return current_app.config["WARNING_ARCHIVING_PERIOD"]


class CalendarEventVisibility(IntEnum):
    public = 0
    users = 1
    private = 2


class CalendarEvent(Base):
    __tablename__ = "calendar_events"
    __bind_key__ = "app"

    id: Mapped[int] = mapped_column(primary_key=True)
    level: Mapped[gv.WarningLevel] = mapped_column(SQLIntEnum(gv.WarningLevel), default=gv.WarningLevel.low)
    visibility: Mapped[CalendarEventVisibility] = mapped_column(
        SQLIntEnum(CalendarEventVisibility), default=CalendarEventVisibility.users)
    title: Mapped[str] = mapped_column(sa.String(length=256))
    description: Mapped[Optional[str]] = mapped_column(sa.String(length=2048))
    created_on: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    created_by: Mapped[str] = mapped_column(sa.ForeignKey("users.id"))
    start_time: Mapped[datetime] = mapped_column(UtcDateTime)
    end_time: Mapped[datetime] = mapped_column(UtcDateTime)
    active: Mapped[bool] = mapped_column(default=True)

    # relationship
    user: Mapped[list["User"]] = relationship(back_populates="calendar")

    @classmethod
    def _filter_by_visibility(
            cls,
            stmt: Select,
            visibility: CalendarEventVisibility,
            user: UserMixin = anonymous_user,
    ) -> Select:
        if user.is_anonymous:
            visibility = CalendarEventVisibility.public
        # If `visibility` is less than private, should return all the events
        #  with a level lower or equal to `visibility`
        if visibility < CalendarEventVisibility.private:
            stmt = stmt.where(cls.visibility <= visibility)
        else:
            # If visibility is private, should return all the events with a level
            #  lower than private and the private events created by the user
            if not user.can(Permission.ADMIN):
                stmt = stmt.where(
                    (cls.visibility <= CalendarEventVisibility.users)
                    | (cls.created_by == user.id)
                )
            # Admin users should be able to see everything
        return stmt

    @classmethod
    def _filter_by_datetime(
            cls,
            stmt: Select,
            start_time: datetime | None,
            end_time: datetime | None,
    ) -> Select:
        if start_time is not None:
            stmt = stmt.where(
                (cls.start_time >= start_time)
                | (cls.end_time >= start_time)
            )
        if end_time is not None:
            stmt = stmt.where(
                (cls.start_time <= end_time)
                | (cls.end_time <= end_time)
            )
        return stmt

    @classmethod
    async def create(
            cls,
            session: AsyncSession,
            creator_id: int,
            values: dict,
    ) -> None:
        values["created_by"] = creator_id
        stmt = insert(cls).values(values)
        await session.execute(stmt)

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            *,
            event_id: int,
    ) -> Self | None:
        stmt = select(cls).where(cls.id == event_id)
        result = await session.execute(stmt)
        return result.scalars().one_or_none()

    @classmethod
    async def get_multiple(
            cls,
            session: AsyncSession,
            *,
            visibility: CalendarEventVisibility = CalendarEventVisibility.users,
            start_time: datetime | None = None,
            end_time: datetime | None = None,
            page: int = 0,
            per_page: int = 20,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .where(
                (cls.active == True)
                & (cls.visibility <= visibility)
            )
            .order_by(cls.start_time.asc())
        )
        stmt = paginate(stmt, page, per_page)
        stmt = cls._filter_by_datetime(stmt, start_time, end_time)
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def get_with_visibility(
            cls,
            session: AsyncSession,
            *,
            event_id: int,
            user: UserMixin,
    ) -> Self | None:
        stmt = select(cls).where(cls.id == event_id)
        visibility = CalendarEventVisibility.private if user.is_authenticated \
                     else CalendarEventVisibility.public
        stmt = cls._filter_by_visibility(stmt, visibility, user)
        result = await session.execute(stmt)
        return result.scalars().one_or_none()

    @classmethod
    async def get_multiple_with_visibility(
            cls,
            session: AsyncSession,
            *,
            user: UserMixin,
            visibility: CalendarEventVisibility = CalendarEventVisibility.public,
            start_time: datetime | None = None,
            end_time: datetime | None = None,
            page: int = 0,
            per_page: int = 20,
    ) -> Sequence[Self]:
        stmt = (
            select(cls)
            .where(cls.active == True)
            .order_by(cls.start_time.asc())
        )
        stmt = cls._filter_by_visibility(stmt, visibility, user)
        stmt = paginate(stmt, page, per_page)
        stmt = cls._filter_by_datetime(stmt, start_time, end_time)
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def update(
            cls,
            session: AsyncSession,
            event_id: int,
            values: dict
    ) -> None:
        stmt = (
            update(cls)
            .where(cls.id == event_id)
            .values({
                key: value
                for key, value in values.items()
                if value is not MISSING
            })
        )
        await session.execute(stmt)

    @classmethod
    async def inactivate(
            cls,
            session: AsyncSession,
            event_id: int,
    ) -> None:
        stmt = (
            update(cls)
            .where(cls.id == event_id)
            .values({"active": False})
        )
        await session.execute(stmt)


class GaiaJob(Base):
    __tablename__ = "gaia_jobs"
    __bind_key__ = "app"

    id: Mapped[int] = mapped_column(primary_key=True)
    command: Mapped[str] = mapped_column(sa.String(length=512))
    arguments: Mapped[str] = mapped_column(sa.String(length=512))
    done: Mapped[bool] = mapped_column(default=False)


# ---------------------------------------------------------------------------
#   Wiki topics and articles
# ---------------------------------------------------------------------------
class WikiArticleNotFound(KeyError):
    pass


class ModificationType(StrEnum):
    creation = enum.auto()
    deletion = enum.auto()
    update = enum.auto()


class AssociationWikiTagTopic(Base, UpsertCRUDMixin):
    __tablename__ = "association_wiki_tag_topic"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint("tag_id", "topic_id", name="uq_tag_id_topic_id"),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    tag_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("wiki_tags.id"))
    topic_id: Mapped[int] = mapped_column(sa.Integer, sa.ForeignKey("wiki_topics.id"))


class AssociationWikiTagArticle(Base, UpsertCRUDMixin):
    __tablename__ = "association_wiki_tag_article"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint("tag_id", "article_id", name="uq_tag_id_article_id"),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    tag_id: Mapped[int] = mapped_column(sa.ForeignKey("wiki_tags.id"))
    article_id: Mapped[int] = mapped_column(sa.ForeignKey("wiki_articles.id"))


class AssociationWikiTagPicture(Base, UpsertCRUDMixin):
    __tablename__ = "association_wiki_tag_picture"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint("tag_id", "picture_id", name="uq_tag_id_picture_id"),
    )

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    tag_id: Mapped[int] = mapped_column(sa.ForeignKey("wiki_tags.id"))
    picture_id: Mapped[int] = mapped_column(sa.ForeignKey("wiki_pictures.id"))


class WikiTag(Base, UpsertCRUDMixin, AsyncAttrs):
    __tablename__ = "wiki_tags"
    __bind_key__ = "app"
    _lookup_keys = ["slug"]

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(length=64))
    slug: Mapped[str] = mapped_column(sa.String(length=64), unique=True)
    description: Mapped[Optional[str]] = mapped_column(sa.String(length=512))

    # relationship
    topics: Mapped[list[WikiTopic]] = relationship(
        back_populates="tags", secondary=AssociationWikiTagTopic.__table__)
    articles: Mapped[list[WikiArticle]] = relationship(
        back_populates="tags", secondary=AssociationWikiTagArticle.__table__)
    pictures: Mapped[list[WikiPicture]] = relationship(
        back_populates="tags", secondary=AssociationWikiTagPicture.__table__)

    @classmethod
    async def create(
            cls,
            session: AsyncSession,
            /,
            values: dict | None = None,
            _on_conflict_do: on_conflict_opt = None,
            **lookup_keys: lookup_keys_type,
    ) -> None:
        lookup_keys["slug"] = slugify(lookup_keys["name"])
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do,**lookup_keys)

    @classmethod
    async def create_multiple(
            cls,
            session: AsyncSession,
            /,
            values: list[dict],
            _on_conflict_do: on_conflict_opt = None,
    ) -> None:
        for value in values:
            value["slug"] = slugify(value["name"])
        await super().create_multiple(
            session, values=values, _on_conflict_do=_on_conflict_do)


AssociationWikiTagTables = (
    AssociationWikiTagTopic | AssociationWikiTagArticle | AssociationWikiTagPicture)


class WikiTagged:
    if t.TYPE_CHECKING:
        id: int

    @classmethod
    def _generate_get_query(
            cls,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Select:
        lookup_keys["status"] = True
        tags_name: list[str] | None = lookup_keys.pop("tags_name", None)  #ty: ignore[invalid-assignment]
        stmt = super()._generate_get_query(offset, limit, order_by, **lookup_keys)  # ty: ignore[missing-attribute]
        if tags_name:
            stmt = stmt.join(WikiTag.articles)
            if isinstance(tags_name, list):
                stmt = stmt.where(WikiTag.name.in_(tags_name))
            else:
                stmt = stmt.where(WikiTag.name == tags_name)
        return stmt

    async def attach_tags(
            self,
            session: AsyncSession,
            association: type[AssociationWikiTagTables],
            object_key: str,
            tags_name: list[str],
    ) -> None:
        """Replace the tags attached to the object.

        :param association: the association model linking the tags to the
                            object's model
        :param object_key: the name of the `association` column referencing
                           the object
        """
        # Clear all tags
        stmt = (
            delete(association)
            .where(getattr(association, object_key) == self.id)
        )
        await session.execute(stmt)
        # Attach the tags
        if isinstance(tags_name, str):
            tags_name = [tags_name]
        for tag_name in tags_name:
            slug = slugify(tag_name)
            tag = await WikiTag.get(session, slug=slug)
            if tag is None:
                await WikiTag.create(session, name=tag_name)
                tag = await WikiTag.get(session, slug=slug)
            await association.create(
                session,
                **{object_key: self.id, "tag_id": tag.id},
                _on_conflict_do="nothing",
            )


class WikiObject:
    @staticmethod
    def static_dir() -> ioPath:
        return ioPath(current_app.static_dir)

    @staticmethod
    def wiki_dir() -> ioPath:
        return ioPath(current_app.wiki_dir)

    @classmethod
    def get_rel_path(cls, abs_path: ioPath) -> ioPath:
        return abs_path.relative_to(cls.static_dir())

    @staticmethod
    def inject_slug(lookup_keys: dict, values: dict) -> tuple[dict, dict]:
        # Generate the slug if none is provided
        if "slug" not in lookup_keys:
            if "name" not in lookup_keys:
                raise ValueError("Either `name` or `slug` must be provided")
            values["name"] = name = lookup_keys.pop("name")
            lookup_keys["slug"] = slug = slugify(name)
            if not slug:
                raise ValueError("The name must contain at least one letter or digit")
        return lookup_keys, values


class WikiTopic(Base, WikiTagged, UpsertCRUDMixin, WikiObject):
    __tablename__ = "wiki_topics"
    __bind_key__ = "app"
    _lookup_keys = ["slug"]

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(length=64))
    slug: Mapped[str] = mapped_column(sa.String(length=64), unique=True)
    description: Mapped[Optional[str]] = mapped_column(sa.Text)
    template: Mapped[Optional[str]] = mapped_column(sa.Text)
    status: Mapped[bool] = mapped_column(default=True)

    # relationship
    articles: Mapped[list[WikiArticle]] = relationship(back_populates="topic")
    tags: Mapped[list[WikiTag]] = relationship(
        back_populates="topics", secondary=AssociationWikiTagTopic.__table__, lazy="selectin")

    def __repr__(self) -> str:
        return f"<WikiTopic({self.name}, slug={self.slug})>"

    @property
    def tags_slug(self) -> list[str]:
        return [tag.slug for tag in self.tags]

    @classmethod
    async def create(
            cls,
            session: AsyncSession,
            /,
            values: dict | None = None,
            _on_conflict_do: on_conflict_opt = None,
            **lookup_keys: lookup_keys_type,
    ) -> None:
        values = values or {}
        lookup_keys, values = cls.inject_slug(lookup_keys, values)
        # Create the topic info
        tags_name: list[str] = values.pop("tags_name", [])
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do, **lookup_keys)
        if tags_name:
            topic = await cls.get(session, **lookup_keys)
            await topic.attach_tags(
                session, AssociationWikiTagTopic, "topic_id", tags_name)

    @classmethod
    async def update(
            cls,
            session: AsyncSession,
            /,
            values: dict,
            **lookup_keys: lookup_keys_type,
    ) -> None:
        tags_name: list[str] = values.pop("tags_name", [])
        await super().update(session, values=values, **lookup_keys)
        if tags_name:
            topic = await cls.get(session, **lookup_keys)
            await topic.attach_tags(
                session, AssociationWikiTagTopic, "topic_id", tags_name)

    @classmethod
    async def delete(
            cls,
            session: AsyncSession,
            /,
            **lookup_keys: lookup_keys_type,
    ) -> None:
        return await super().update(session, values={"status": False}, **lookup_keys)

    async def create_template(self, session: AsyncSession, /, template: str) -> None:
        await super().update(session, values={"template": template}, slug=self.slug)

    async def get_template(self) -> str:
        template = self.template
        if template is None:
            raise WikiArticleNotFound
        return template


class WikiArticle(Base, WikiTagged, UpsertCRUDMixin, WikiObject):
    __tablename__ = "wiki_articles"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint(
            "topic_slug", "slug",
            name="uq_wiki_articles_slug"
        ),
    )
    _lookup_keys = ["topic_slug", "slug"]

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_slug: Mapped[str] = mapped_column(sa.String(length=64), sa.ForeignKey("wiki_topics.slug"))
    name: Mapped[str] = mapped_column(sa.String(length=64))
    slug: Mapped[str] = mapped_column(sa.String(length=64))
    author_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id"))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    version: Mapped[int] = mapped_column(default=1)
    description: Mapped[Optional[str]] = mapped_column(sa.Text)
    content: Mapped[str] = mapped_column(sa.Text)
    status: Mapped[bool] = mapped_column(default=True)

    # relationship
    topic: Mapped[WikiTopic] = relationship(back_populates="articles", lazy="selectin")
    pictures: Mapped[list[WikiPicture]] = relationship(back_populates="article")
    tags: Mapped[list[WikiTag]] = relationship(
        back_populates="articles", secondary=AssociationWikiTagArticle.__table__, lazy="selectin")
    versions: Mapped[list[WikiArticleVersion]] = relationship(back_populates="article")
    author: Mapped[User] = relationship()

    def __repr__(self) -> str:
        return (
            f"<WikiArticle("
            f"{self.topic_name}-{self.name}, "
            f"slug={self.topic_slug}-{self.slug}"
            f")>"
        )

    @property
    def topic_name(self) -> str:
        return self.topic.name

    @property
    def tags_slug(self) -> list[str]:
        return [tag.slug for tag in self.tags]

    @classmethod
    async def create(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: dict,  # Must contain "content": str
            author_id: int,
            _on_conflict_do: on_conflict_opt = None,
            **lookup_keys: lookup_keys_type,  # Must contain "topic_slug": str and "name": str
    ) -> None:
        lookup_keys, values = cls.inject_slug(lookup_keys, values)
        # Verify topic slug
        topic_slug = lookup_keys["topic_slug"]
        topic = await WikiTopic.get(session, slug=topic_slug)
        if topic is None:
            raise WikiArticleNotFound
        # Create the article
        values["author_id"] = author_id
        tags_name: list[str] = values.pop("tags_name", [])
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do, **lookup_keys)
        if tags_name:
            article = await cls.get(session, topic_slug=topic_slug, slug=lookup_keys["slug"])
            # Article can't be None as it was created just before
            assert article is not None
            await article.attach_tags(
                session, AssociationWikiTagArticle, "article_id", tags_name)

    @classmethod
    async def get(
            cls,
            session: AsyncSession,
            /,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,  # Must contain "topic_slug", "slug"
    ) -> Self | None:
        stmt = cls._generate_get_query(**lookup_keys)
        result = await session.execute(stmt)
        return result.scalars().one_or_none()

    @classmethod
    async def get_multiple(
            cls,
            session: AsyncSession,
            /,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Sequence[Self]:
        stmt = cls._generate_get_query(offset, limit, order_by, **lookup_keys)
        result = await session.execute(stmt)
        return result.scalars().all()

    @classmethod
    async def get_by_id(cls, session: AsyncSession, article_id: int) -> Self | None:
        stmt = select(cls).where(cls.id == article_id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    @classmethod
    async def update(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: dict,
            author_id: int,
            **lookup_keys: lookup_keys_type,  # Must contain "topic_slug": str and "slug": str
    ) -> None:
        # Get the original article
        topic_slug = lookup_keys["topic_slug"]
        slug = lookup_keys["slug"]
        article = await cls.get(session, topic_slug=topic_slug, slug=slug)
        if not article:
            raise WikiArticleNotFound
        # Update the article info
        tags_name: list[str] = values.pop("tags_name", [])
        # If there is some new content, store the older article version
        if "description" in values or "content" in values:
            await WikiArticleVersion.create(
                session,
                article_id=article.id,
                version=article.version,
                values={
                    "author_id": article.author_id,
                    "timestamp": article.timestamp,
                    "content": article.content,
                    "description": article.description,
                }
            )
            values["version"] = article.version + 1
        values["author_id"] = author_id
        values["timestamp"] = datetime.now(timezone.utc)
        await super().update(session, values=values, **lookup_keys)
        if tags_name:
            article = await cls.get(session, topic_slug=topic_slug, slug=slug)
            # Article shouldn't be None as it was updated just before
            assert article is not None
            await article.attach_tags(
                session, AssociationWikiTagArticle, "article_id", tags_name)

    @classmethod
    async def delete(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            author_id: int,
            **lookup_keys: lookup_keys_type,
    ) -> None:
        topic_slug = lookup_keys["topic_slug"]
        slug = lookup_keys["slug"]
        # Mark the article as inactive
        try:
            await super().update(
                session,
                topic_slug=topic_slug,
                slug=slug,
                values={"author_id": author_id, "status": False},
            )
        except IntegrityError:
            raise WikiArticleNotFound


class WikiArticleVersion(Base, UpsertCRUDMixin):
    __tablename__ = "wiki_articles_versions"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint(
            "article_id", "version",
            name="uq_wiki_articles_versions_article_id"
        ),
    )
    _lookup_keys = ["article_id", "version"]

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(sa.ForeignKey("wiki_articles.id"))
    author_id: Mapped[Optional[int]] = mapped_column(sa.ForeignKey("users.id"))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime)  # copied, no default
    version: Mapped[int] = mapped_column()  # copied, no default
    description: Mapped[Optional[str]] = mapped_column(sa.Text)
    content: Mapped[str] = mapped_column(sa.Text)

    # relationship
    article: Mapped[WikiArticle] = relationship(back_populates="versions", lazy="selectin")
    author: Mapped[User] = relationship()

    def __repr__(self) -> str:
        return (
            f"<WikiArticleModification({self.article_id}, version={self.version})>"
        )

    @property
    def topic_name(self) -> str:  # Needed for response formatting
        return self.article.topic.name

    @property
    def article_name(self) -> str:  # Needed for response formatting
        return self.article.name

    @classmethod
    async def get_previous_version(
            cls,
            session: AsyncSession,
            /,
            article_id: int,
    ) -> Self | None:
        return await cls.get(
            session, article_id=article_id, limit=1, order_by=cls.version.desc())


class WikiPicture(Base, WikiTagged, UpsertCRUDMixin, WikiObject):
    __tablename__ = "wiki_pictures"
    __bind_key__ = "app"
    __table_args__ = (
        UniqueConstraint(
            "article_id", "slug",
            name="uq_wiki_pictures_article_id"
        ),
    )
    _lookup_keys = ["article_id", "slug"]  # Search by topic_slug, article_slug and slug

    id: Mapped[int] = mapped_column(primary_key=True)
    article_id: Mapped[int] = mapped_column(sa.ForeignKey("wiki_articles.id"))
    name: Mapped[str] = mapped_column(sa.String(length=64))
    slug: Mapped[str] = mapped_column(sa.String(length=64))
    author_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id"))
    timestamp: Mapped[datetime] = mapped_column(UtcDateTime, default=func.current_timestamp())
    hash: Mapped[str] = mapped_column(sa.String(length=64))
    extension: Mapped[str] = mapped_column(sa.String(length=8))
    description: Mapped[Optional[str]] = mapped_column(sa.Text)
    status: Mapped[bool] = mapped_column(default=True)

    # relationship
    article: Mapped[WikiArticle] = relationship(back_populates="pictures", lazy="selectin")
    tags: Mapped[list[WikiTag]] = relationship(
        back_populates="pictures", secondary=AssociationWikiTagPicture.__table__, lazy="selectin")

    def __repr__(self) -> str:
        return (
            f"<WikiPicture("
            f"{self.topic_name}-{self.article_name}-{self.name}, "
            f"slug={self.topic_slug}-{self.article_slug}-{self.slug}"
            f")>"
        )

    @property
    def topic_name(self) -> str:
        return self.article.topic_name

    @property
    def topic_slug(self) -> str:
        return self.article.topic_slug

    @property
    def article_name(self) -> str:
        return self.article.name

    @property
    def article_slug(self) -> str:
        return self.article.slug

    @property
    def tags_slug(self) -> list[str]:
        return [tag.slug for tag in self.tags]

    @property
    def filename(self) -> str:
        return f"{self.hash}.{self.extension}"

    @classmethod
    def get_path(cls, filename: str) -> ioPath:
        return cls.wiki_dir() / filename

    @property
    def path(self) -> ioPath:
        abs_path = self.get_path(self.filename)
        return self.get_rel_path(abs_path)

    @staticmethod
    def _process_image(image: bytes, img_type: ImageType) -> tuple[bytes, str, ImageType]:
        img = decode_image(image)
        img = downscale_image(img)
        img, img_type = encode_image(img, img_type)
        digest = sha256(img).hexdigest()
        return img, digest, img_type

    @classmethod
    async def set_image(cls, image: bytes) -> tuple[str, ImageType]:
        img_type = get_image_type(image)
        if img_type is None:
            raise ValueError(
                f"This image type is not supported. Types supported: "
                f"{humanize_list([*consts.SUPPORTED_IMAGE_EXTENSIONS])}"
            )
        content, digest, img_type = await run_sync(cls._process_image, image, img_type)
        path = cls.get_path(f"{digest}.{img_type}")
        if not await path.exists():
            # Rename once complete, so a partial file never has a valid name
            tmp_path = path.with_name(f"{uuid4().hex}.tmp")
            try:
                await tmp_path.write_bytes(content)
                await tmp_path.replace(path)
            finally:
                await tmp_path.unlink(missing_ok=True)
        return digest, img_type

    async def get_image(self) -> bytes:
        path = self.get_path(self.filename)
        async with await path.open("rb") as f:
            image = await f.read()
            return image

    @classmethod
    def _generate_get_query(
            cls,
            offset: int | None = None,
            limit: int | None = None,
            order_by: str | UnaryExpression | None = None,
            **lookup_keys: list[query_keys_type] | query_keys_type | None,
    ) -> Select:
        lookup_keys["status"] = True
        topic_slug = lookup_keys.pop("topic_slug", None)
        article_slug = lookup_keys.pop("article_slug", None)
        if (
                "article_id" not in lookup_keys
                and not (topic_slug and article_slug)
        ):
            raise ValueError(
                "You should provide either `article_id`, "
                "or `topic_slug` and `article_slug`."
            )

        stmt = super()._generate_get_query(offset, limit, order_by, **lookup_keys)

        if "article_id" not in lookup_keys:
            stmt = stmt.join(WikiArticle.pictures)
            local_vars = locals()
            for arg in ("topic_slug", "article_slug"):
                value = local_vars.get(arg)
                if arg.startswith("article"):
                    arg = arg[8:]
                if value:
                    wiki_article_col = getattr(WikiArticle, arg)
                    if isinstance(value, list):
                        stmt = stmt.where(wiki_article_col.in_(value))
                    else:
                        stmt = stmt.where(wiki_article_col == value)
        return stmt

    @classmethod
    async def _get_linked_article(
            cls,
            session: AsyncSession,
            lookup_keys: dict,
    ) -> tuple[dict, WikiArticle]:
        topic_slug: str = lookup_keys.pop("topic_slug", None)
        article_slug: str = lookup_keys.pop("article_slug", None)
        if "article_id" in lookup_keys:
            article = await WikiArticle.get_by_id(session, lookup_keys["article_id"])
        else:
            if not (topic_slug and article_slug):
                raise ValueError(
                    "You should provide either `article_id`, "
                    "or `topic_slug` and `article_slug`."
                )
            article = await WikiArticle.get(
                session, topic_slug=topic_slug, slug=article_slug)
        if article is None:
            raise WikiArticleNotFound
        lookup_keys["article_id"] = article.id
        return lookup_keys, article

    @classmethod
    async def create(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: dict,  # content, extension
            author_id: int,
            _on_conflict_do: on_conflict_opt = None,
            **lookup_keys: lookup_keys_type,  # article_id, name
    ) -> None:
        values = values or {}
        lookup_keys, article = await cls._get_linked_article(session, lookup_keys)
        lookup_keys, values = cls.inject_slug(lookup_keys, values)
        # Save the content
        content = values.pop("content")
        # Save the picture content
        digest, extension = await cls.set_image(content)
        # Create the picture info
        values["author_id"] = author_id
        values["hash"] = digest
        values["extension"] = extension
        tags_name: list[str] = values.pop("tags_name", [])
        await super().create(
            session, values=values, _on_conflict_do=_on_conflict_do, **lookup_keys)
        if tags_name:
            picture = await cls.get(
                session, article_id=article.id, slug=lookup_keys["slug"])
            # Picture shouldn't be None as it was created just before
            assert picture is not None
            await picture.attach_tags(
                session, AssociationWikiTagPicture, "picture_id", tags_name)

    @classmethod
    async def update(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            values: dict,  # description
            author_id: int,
            **lookup_keys: lookup_keys_type,  # article_id, name
    ) -> None:
        values = values or {}
        if "content" in values:
            raise ValueError(
                "You cannot update a picture content, create a new one"
            )
        lookup_keys, article = await cls._get_linked_article(session, lookup_keys)
        lookup_keys["article_id"] = article.id
        values["author_id"] = author_id
        await super().update(session, values=values, **lookup_keys)

    @classmethod
    async def delete(  # ty: ignore[incompatible-method-override]
            cls,
            session: AsyncSession,
            /,
            author_id: int,
            **lookup_keys: lookup_keys_type,  # article_id, slug
    ) -> None:
        lookup_keys, article = await cls._get_linked_article(session, lookup_keys)
        picture = await cls.get(session, article_id=article.id, slug=lookup_keys["slug"])
        if picture is None:
            raise WikiArticleNotFound
        # Mark the picture as inactive
        await super().update(
            session,
            article_id=article.id,
            slug=lookup_keys["slug"],
            values={
                "author_id": author_id,
                "status": False
            },
        )
