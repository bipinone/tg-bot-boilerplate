import json
import logging
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

class I18nService:
    """Multi-language localization service with JSON locale files."""

    SUPPORTED_LANGUAGES: Dict[str, str] = {
        "en": "English 🇬🇧",
        "hi": "हिन्दी 🇮🇳"
    }

    def __init__(self, locales_dir: Optional[Path] = None):
        self.locales_dir = locales_dir or Path(__file__).parent / "locales"
        self._translations: Dict[str, Dict[str, str]] = {}
        self.load_locales()

    def load_locales(self) -> None:
        """Loads all JSON translation files from locales directory."""
        if not self.locales_dir.exists():
            logger.warning("Locales directory not found at: %s", self.locales_dir)
            return

        for file_path in self.locales_dir.glob("*.json"):
            lang = file_path.stem
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    self._translations[lang] = json.load(f)
                logger.debug("Loaded locale '%s' (%d keys)", lang, len(self._translations[lang]))
            except Exception as e:
                logger.error("Failed loading locale file %s: %s", file_path, e)

    async def sync_with_db(self, db: Any) -> None:
        """Seeds default locale keys into DB if missing, then loads all DB texts into cache."""
        existing_rows = await db.get_all_texts()
        existing = {(r["lang"], r["key"]): r["value"] for r in existing_rows}

        for lang, mapping in self._translations.items():
            for key, val in mapping.items():
                if (lang, key) not in existing:
                    await db.set_text(key, lang, val)
                    existing[(lang, key)] = val

        for (lang, key), val in existing.items():
            self._translations.setdefault(lang, {})[key] = val
        logger.info("Synced %d dynamic bot texts from database.", len(existing))

    async def set_text(self, db: Any, key: str, lang: str, value: str) -> None:
        """Updates a dynamic bot text in DB and live in-memory cache."""
        lang_code = (lang or "en").lower()
        await db.set_text(key, lang_code, value)
        self._translations.setdefault(lang_code, {})[key] = value

    async def delete_text(self, db: Any, key: str, lang: str) -> bool:
        """Deletes a dynamic bot text from DB and in-memory cache."""
        lang_code = (lang or "en").lower()
        ok = await db.delete_text(key, lang_code)
        if lang_code in self._translations:
            self._translations[lang_code].pop(key, None)
        return ok

    def get_all_cached(self) -> Dict[str, Dict[str, str]]:
        """Returns a copy of all cached translations."""
        return {lang: dict(keys) for lang, keys in self._translations.items()}

    def t(self, key: str, lang: str = "en", **kwargs: Any) -> str:
        """Translates a key into the target language with formatting kwargs and English fallback."""
        lang_code = lang.lower() if lang else "en"
        # Fallback to English if language not supported
        if lang_code not in self._translations:
            lang_code = "en"

        text = self._translations.get(lang_code, {}).get(key)
        if text is None:
            # Fallback to English key
            text = self._translations.get("en", {}).get(key, key)

        if kwargs:
            try:
                return text.format(**kwargs)
            except Exception:
                return text
        return text

# Global singleton
i18n = I18nService()
