from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.security import (
    create_access_token,
    get_password_hash,
    verify_password,
)
from backend.app.models.user import User
from backend.app.schemas.user import UserCreate


def register_user(db: Session, user_data: UserCreate) -> User:
    """Register a user with a securely hashed password."""
    normalized_username = user_data.username.strip()
    normalized_email = str(user_data.email).strip().lower()

    if db.scalar(select(User.id).where(User.username == normalized_username)) is not None:
        raise ValueError("Username is already registered")

    if db.scalar(select(User.id).where(User.email == normalized_email)) is not None:
        raise ValueError("Email is already registered")

    user = User(
        username=normalized_username,
        email=normalized_email,
        password_hash=get_password_hash(user_data.password),
    )

    try:
        db.add(user)
        db.commit()
        db.refresh(user)
        return user
    except IntegrityError as exc:
        db.rollback()
        orig = getattr(exc, "orig", exc)
        err_text = str(orig).lower()
        pgcode = getattr(orig, "pgcode", None) or (
            orig.args[0].get("C") if getattr(orig, "args", None) and isinstance(orig.args[0], dict) else None
        )
        is_unique = (
            pgcode == "23505"
            or "unique" in err_text
            or "duplicate" in err_text
        )
        if not is_unique:
            raise
        if "username" in err_text:
            raise ValueError("Username is already registered") from exc
        if "email" in err_text:
            raise ValueError("Email is already registered") from exc
        raise ValueError("Username or email is already registered") from exc
    except Exception:
        db.rollback()
        raise


def authenticate_user(
    db: Session,
    email: str,
    password: str,
) -> User | None:
    """Authenticate a user using email and password."""

    user = db.scalar(
        select(User).where(User.email == email.strip().lower())
    )

    if user is None:
        return None

    if not verify_password(password, user.password_hash):
        return None

    return user


def login_user(
    db: Session,
    email: str,
    password: str,
) -> dict | None:
    """Authenticate a user and issue an access token."""

    user = authenticate_user(db, email, password)

    if user is None:
        return None

    token = create_access_token(subject=str(user.id))

    return {
        "access_token": token,
        "token_type": "bearer",
    }
