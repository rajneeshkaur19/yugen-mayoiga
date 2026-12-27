"""Pytest fixtures for Yūgen Mayoiga backend and integration tests."""

import os
import uuid
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from backend.app.ai.providers import HEALTH_TRACKER
from backend.app.api.auth import get_db
from backend.app.core.security import create_access_token, get_password_hash
from backend.app.database.base import Base
from backend.app.database.connection import DATABASE_URL
from backend.app.main import app
import backend.app.models  # noqa: F401  Ensure all ORM models (incl. SceneCharacter) register on Base.metadata
from backend.app.models.character import Character
from backend.app.models.character_traits import CharacterTraits
from backend.app.models.choice import Choice
from backend.app.models.ending import Ending
from backend.app.models.scene import Scene
from backend.app.models.story import Story
from backend.app.models.user import User


_TEST_ENGINE: Engine | None = None
_TEST_SESSION_LOCAL: sessionmaker[Session] | None = None
_SCHEMA_INITIALIZED = False


@pytest.fixture(autouse=True)
def _reset_ai_circuit_breaker() -> Generator[None, None, None]:
    """Ensure global provider circuit breaker state does not leak across independent tests."""
    HEALTH_TRACKER.reset()
    try:
        yield
    finally:
        HEALTH_TRACKER.reset()


def _get_isolated_test_database_url() -> str:
    """Return an explicitly configured, isolated test database URL or fail safely."""
    test_url = (os.getenv("TEST_DATABASE_URL") or "").strip()
    if not test_url:
        raise RuntimeError(
            "TEST_DATABASE_URL is not set. Refusing to run database tests against "
            "the development DATABASE_URL. Set TEST_DATABASE_URL to a dedicated test "
            "database (e.g. postgresql+pg8000://<user>:<password>@127.0.0.1:5432/yugen_mayoiga_test)."
        )

    if DATABASE_URL and test_url == DATABASE_URL.strip():
        raise RuntimeError(
            "TEST_DATABASE_URL matches DATABASE_URL. Refusing to run tests against "
            "the development/production database."
        )

    parsed_test = make_url(test_url)
    db_name = (parsed_test.database or "").strip()
    if not db_name or "test" not in db_name.lower():
        raise RuntimeError(
            f"Refusing to run tests against non-test database '{db_name or '<empty>'}'. "
            "TEST_DATABASE_URL must target an isolated database whose name contains 'test'."
        )

    if DATABASE_URL:
        parsed_dev = make_url(DATABASE_URL)
        if (
            parsed_test.host == parsed_dev.host
            and parsed_test.port == parsed_dev.port
            and db_name == (parsed_dev.database or "").strip()
        ):
            raise RuntimeError(
                f"TEST_DATABASE_URL targets the same database ('{db_name}') as DATABASE_URL. "
                "Refusing to run tests against the development database."
            )

    return test_url


def _ensure_test_session_factory() -> sessionmaker[Session]:
    """Lazily initialize the isolated test engine, schema, and session factory."""
    global _TEST_ENGINE, _TEST_SESSION_LOCAL, _SCHEMA_INITIALIZED
    if _TEST_SESSION_LOCAL is None:
        test_url = _get_isolated_test_database_url()
        _TEST_ENGINE = create_engine(test_url, pool_pre_ping=True)
        _TEST_SESSION_LOCAL = sessionmaker(
            bind=_TEST_ENGINE,
            autoflush=False,
            expire_on_commit=False,
        )
    if not _SCHEMA_INITIALIZED and _TEST_ENGINE is not None:
        Base.metadata.create_all(bind=_TEST_ENGINE, checkfirst=True)
        _SCHEMA_INITIALIZED = True
    return _TEST_SESSION_LOCAL


@pytest.fixture(scope="function")
def db_session() -> Generator[Session, None, None]:
    """Provide a database session bound strictly to the isolated TEST_DATABASE_URL."""
    session_factory = _ensure_test_session_factory()
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(scope="function")
def client() -> Generator[TestClient, None, None]:
    """FastAPI TestClient fixture with get_db overridden to the isolated test database."""
    session_factory = _ensure_test_session_factory()

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture(scope="function")
def test_user(db_session: Session) -> User:
    """Create a temporary test user in PostgreSQL."""
    uid = uuid.uuid4().hex[:8]
    user = User(
        username=f"tester_{uid}",
        email=f"tester_{uid}@example.com",
        password_hash=get_password_hash("test_password123"),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture(scope="function")
def other_user(db_session: Session) -> User:
    """Create a second distinct user to test authorization/ownership isolation."""
    uid = uuid.uuid4().hex[:8]
    user = User(
        username=f"other_{uid}",
        email=f"other_{uid}@example.com",
        password_hash=get_password_hash("other_password123"),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture(scope="function")
def auth_headers(test_user: User) -> dict[str, str]:
    """Return JWT Bearer authorization headers for test_user."""
    token = create_access_token(subject=str(test_user.id))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="function")
def other_auth_headers(other_user: User) -> dict[str, str]:
    """Return JWT Bearer authorization headers for other_user."""
    token = create_access_token(subject=str(other_user.id))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="function")
def setup_story(db_session: Session, test_user: User) -> dict:
    """Create a complete test story with 2 scenes, a choice, a character, and an ending."""
    uid = uuid.uuid4().hex[:6]
    story = Story(
        user_id=test_user.id,
        title=f"Test Tale {uid}",
        genre="Mystery",
        theme="Isolation",
        tone="Eerie",
        season="Autumn",
        length="short",
        status="active",
    )
    db_session.add(story)
    db_session.flush()

    # Scenes
    scene1 = Scene(
        story_id=story.id,
        scene_number=1,
        content="Standing before the creaking wooden gate of Mayoiga.",
        location="Front Gate",
        mood="Foreboding",
        is_ending=False,
    )
    scene2 = Scene(
        story_id=story.id,
        scene_number=2,
        content="Inside the sunken hearth room, embers still glow.",
        location="Irori Hearth",
        mood="Mysterious",
        is_ending=False,
    )
    scene_ending = Scene(
        story_id=story.id,
        scene_number=3,
        content="The dawn light filters through paper screens. The truth is revealed.",
        location="Garden Shrine",
        mood="Serene",
        is_ending=True,
    )
    db_session.add_all([scene1, scene2, scene_ending])
    db_session.flush()

    # Choice from scene 1 -> scene 2
    choice = Choice(
        story_id=story.id,
        scene_id=scene1.id,
        choice_text="Step across the threshold into the dark corridor.",
        effects={
            "fear": 15,
            "world_door": "unlocked",
            "hidden_truth_discovered": True,
            "yugen_meter": -10,
        },
        next_scene_id=scene2.id,
    )
    db_session.add(choice)

    # Character
    char = Character(
        story_id=story.id,
        name=f"Aki_{uid}",
        role="Guide",
        age=21,
        background="A villager who knows the legends of Mayoiga.",
    )
    db_session.add(char)
    db_session.flush()

    # Traits
    traits = CharacterTraits(
        character_id=char.id,
        openness=70,
        conscientiousness=60,
        extraversion=40,
        agreeableness=65,
        neuroticism=55,
    )
    db_session.add(traits)

    # Ending definition
    ending = Ending(
        story_id=story.id,
        name=f"Dawn of Truth {uid}",
        conditions={"truth_discovered": True},
        seal_text="TRUTH_SEAL",
    )
    db_session.add(ending)
    db_session.commit()

    return {
        "story": story,
        "scene1": scene1,
        "scene2": scene2,
        "scene_ending": scene_ending,
        "choice": choice,
        "character": char,
        "ending": ending,
    }
