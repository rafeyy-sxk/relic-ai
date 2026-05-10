"""Abstract AI client interface for multiple providers."""

from abc import ABC, abstractmethod
from typing import Optional

from src.relic.logger import get_logger

logger = get_logger(__name__)


class AIClientError(Exception):
    """Base exception for AI client errors."""

    pass


class AIClient(ABC):
    """Abstract base class for AI clients."""

    @abstractmethod
    def generate_content(self, prompt: str, temperature: float = 0.3) -> str:
        """Generate content using AI API.

        Args:
            prompt: Input prompt
            temperature: Sampling temperature (0.0-1.0)

        Returns:
            Generated text content

        Raises:
            AIClientError: If generation fails
        """
        pass
