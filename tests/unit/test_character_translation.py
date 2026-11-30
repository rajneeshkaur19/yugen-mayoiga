import pytest

from backend.app.ai.exceptions import AITranslationError
from backend.app.api import characters
from backend.app.api.characters import _translate_character_content
from backend.app.schemas.character import CharacterCreate


def make_character():
    return CharacterCreate(
        name="Mira",
        role="The guardian",
        background="Raised near an ancient forest",
        goals=["Protect the village"],
        fears=["Losing her family"],
        secrets=["Knows the hidden path"],
        visual_description="A cinematic forest guardian",
        visual_prompt_anchor="green cloak, silver pendant",
    )


@pytest.mark.parametrize("language", ["Hindi", "Japanese", "French"])
def test_character_text_is_translated_and_visual_fields_preserved(
    monkeypatch, language
):
    character = make_character()

    class FakeTranslator:
        def translate_batch(self, payload, target_language, preserve_terms):
            assert target_language == language
            assert "Mira" in preserve_terms
            return {
                key: f"{language}: {value}"
                for key, value in payload.items()
            }

    monkeypatch.setattr(characters, "TranslationService", FakeTranslator)

    result = _translate_character_content(character, language)

    assert result.name == "Mira"
    assert result.role.startswith(f"{language}:")
    assert result.background.startswith(f"{language}:")
    assert result.goals[0].startswith(f"{language}:")
    assert result.fears[0].startswith(f"{language}:")
    assert result.secrets[0].startswith(f"{language}:")
    assert result.visual_description == character.visual_description
    assert result.visual_prompt_anchor == character.visual_prompt_anchor


def test_english_character_is_not_translated(monkeypatch):
    character = make_character()

    def unexpected_translator():
        pytest.fail("Translator should not initialize for English")

    monkeypatch.setattr(characters, "TranslationService", unexpected_translator)

    result = _translate_character_content(character, "English")

    assert result is character


def test_incomplete_translation_is_rejected(monkeypatch):
    character = make_character()

    class FakeTranslator:
        def translate_batch(self, payload, target_language, preserve_terms):
            return {}

    monkeypatch.setattr(characters, "TranslationService", FakeTranslator)

    with pytest.raises(ValueError, match="incomplete"):
        _translate_character_content(character, "Hindi")


def test_empty_translation_is_rejected(monkeypatch):
    character = make_character()

    class FakeTranslator:
        def translate_batch(self, payload, target_language, preserve_terms):
            return {key: "" for key in payload}

    monkeypatch.setattr(characters, "TranslationService", FakeTranslator)

    with pytest.raises(ValueError, match="Empty translation"):
        _translate_character_content(character, "French")
