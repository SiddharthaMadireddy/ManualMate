"""
Provider abstraction layer for LLM APIs.
Allows switching between providers easily.
"""

from abc import ABC, abstractmethod
from typing import Optional


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    async def chat(self, messages: list[dict], stream: bool = False) -> str:
        """
        Send messages to the LLM and get a response.

        Args:
            messages: List of message dicts with 'role' and 'content'
            stream: Whether to stream the response

        Returns:
            The LLM's response text
        """
        pass

    @abstractmethod
    def get_name(self) -> str:
        """Return the provider name."""
        pass


class OpenAIProvider(LLMProvider):
    """OpenAI GPT provider implementation."""

    def __init__(self, api_key: str):
        """Initialize with API key.

        Note: In v1, we'll use a simple HTTP client.
        Later we can use official OpenAI SDK.
        """
        self.api_key = api_key
        self.api_base = "https://api.openai.com/v1"
        self.model = "gpt-3.5-turbo"

    async def chat(self, messages: list[dict], stream: bool = False) -> str:
        """Chat with OpenAI API."""
        import httpx

        # Simple async chat with OpenAI
        url = f"{self.api_base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": messages,
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"]

    def get_name(self) -> str:
        return "openai"
