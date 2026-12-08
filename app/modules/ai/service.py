import os
import logging
import aiohttp
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)

class AIProviderService:
    """
    Unified Multi-Provider AI Engine with:
    - Provider Support: OpenAI, Google Gemini, Anthropic Claude, and Custom OpenAI-Compatible (Ollama, Groq, DeepSeek).
    - Conversation Memory (per-user history buffer).
    - System prompt personalization.
    - Fallback handling.
    """

    def __init__(self):
        self.provider = os.getenv("AI_PROVIDER", "openai").lower()
        self.api_key = os.getenv("OPENAI_API_KEY") or os.getenv("GEMINI_API_KEY") or os.getenv("ANTHROPIC_API_KEY", "")
        self.model = os.getenv("AI_MODEL", "gpt-4o-mini")
        self.base_url = os.getenv("AI_BASE_URL", "https://api.openai.com/v1")
        self.system_prompt = os.getenv("AI_SYSTEM_PROMPT", "You are a helpful, concise AI assistant inside a Telegram Bot.")

        # Per-user conversation memory: {user_id: [{"role": "user"|"assistant", "content": "..."}]}
        self.memory: Dict[int, List[Dict[str, str]]] = {}
        self.max_memory_turns: int = 10

    def get_user_history(self, user_id: int) -> List[Dict[str, str]]:
        if user_id not in self.memory:
            self.memory[user_id] = []
        return self.memory[user_id]

    def clear_memory(self, user_id: int) -> None:
        self.memory.pop(user_id, None)

    async def resolve_config(self, db: Optional[Any] = None) -> Dict[str, str]:
        """Resolve AI configuration from DB SaaS settings first, falling back to env."""
        provider = self.provider
        api_key = self.api_key
        model = self.model
        base_url = self.base_url
        system_prompt = self.system_prompt

        if db is not None:
            provider = (await db.get_setting("ai_provider", provider)) or provider
            api_key = (await db.get_setting("ai_api_key", api_key)) or api_key
            model = (await db.get_setting("ai_model", model)) or model
            base_url = (await db.get_setting("ai_base_url", base_url)) or base_url
            system_prompt = (await db.get_setting("ai_system_prompt", system_prompt)) or system_prompt

        return {
            "provider": provider.lower(),
            "api_key": api_key,
            "model": model,
            "base_url": base_url,
            "system_prompt": system_prompt,
        }

    async def generate_response(self, user_id: int, prompt: str, db: Optional[Any] = None) -> str:
        """Generates AI completion with conversation history."""
        cfg = await self.resolve_config(db)
        history = self.get_user_history(user_id)
        history.append({"role": "user", "content": prompt})

        # Trim history
        if len(history) > self.max_memory_turns * 2:
            history = history[-self.max_memory_turns * 2:]
            self.memory[user_id] = history

        # If no API key configured, return informative template response
        if not cfg["api_key"]:
            return (
                f"🤖 <b>AI Assistant ({cfg['provider'].upper()})</b>\n\n"
                f"You asked: <i>{prompt}</i>\n\n"
                "💡 <i>To activate live responses, configure your AI API Key in the Admin Mini App (/admin → SaaS Settings).</i>"
            )

        messages = [{"role": "system", "content": cfg["system_prompt"]}] + history

        try:
            # Standard OpenAI / OpenAI-Compatible completion request
            endpoint = f"{cfg['base_url'].rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {cfg['api_key']}",
                "Content-Type": "application/json"
            }
            payload = {
                "model": cfg["model"],
                "messages": messages,
                "temperature": 0.7,
                "max_tokens": 1000
            }

            async with aiohttp.ClientSession() as session:
                async with session.post(endpoint, json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        reply = data["choices"][0]["message"]["content"]
                        history.append({"role": "assistant", "content": reply})
                        return reply
                    else:
                        error_body = await resp.text()
                        logger.error("AI API returned status %s: %s", resp.status, error_body)
                        return f"⚠️ AI Provider Error ({resp.status}). Please check API configuration."

        except Exception as e:
            logger.exception("AI generation failed: %s", e)
            return "⚠️ Failed to reach AI service. Please try again shortly."

ai_service = AIProviderService()
