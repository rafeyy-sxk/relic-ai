"""Gemini API client with retry logic and error handling."""

import re
import time
from typing import Optional

from google import genai
from google.api_core import exceptions as google_exceptions
from google.genai import types as genai_types

from src.relic.ai_client import AIClient, AIClientError
from src.relic.config import Settings, get_settings
from src.relic.logger import get_logger

logger = get_logger(__name__)


class GeminiClientError(AIClientError):
    """Custom exception for Gemini API errors."""

    pass


class GeminiClient(AIClient):
    """Client for interacting with Google Gemini API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: str = "gemini-2.0-flash",
        max_retries: int = 5,
        retry_delay: float = 1.0,
        timeout: float = 60.0,
    ) -> None:
        """Initialize Gemini client.

        Args:
            api_key: Google API key (defaults to config)
            model_name: Model name to use
            max_retries: Maximum number of retry attempts
            retry_delay: Delay between retries in seconds
            timeout: Request timeout in seconds
        """
        settings = get_settings()
        self.api_key = api_key or settings.google_api_key
        if not self.api_key:
            raise GeminiClientError(
                "Google API key not provided. Please set GOOGLE_API_KEY or GEMINI_API_KEY in your .env file."
            )

        self.model_name = model_name
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.timeout = timeout

        try:
            self.client = genai.Client(api_key=self.api_key)
            logger.info(
                f"Initialized Gemini client with model: {model_name}",
                extra={"extra_fields": {"model": model_name}},
            )
        except Exception as e:
            error_msg = f"Failed to initialize Gemini client: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise GeminiClientError(error_msg) from e

    def generate_content(
        self, prompt: str, temperature: float = 0.3
    ) -> str:
        """Generate content using Gemini API with retry logic.

        Args:
            prompt: Input prompt
            temperature: Sampling temperature (0.0-1.0)

        Returns:
            Generated text content

        Raises:
            GeminiClientError: If generation fails after retries
        """
        # Cooldown period to avoid rate limits
        logger.debug("Cooldown: waiting 5 seconds before API call")
        time.sleep(5)

        last_exception: Optional[Exception] = None

        for attempt in range(1, self.max_retries + 1):
            try:
                logger.debug(
                    f"Generating content (attempt {attempt}/{self.max_retries})",
                    extra={
                        "extra_fields": {
                            "attempt": attempt,
                            "max_retries": self.max_retries,
                        }
                    },
                )

                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=genai.types.GenerateContentConfig(
                        temperature=temperature,
                    ),
                )

                # Extract text from response - new SDK uses .text directly
                response_text = response.text if hasattr(response, "text") else ""

                if not response_text:
                    raise GeminiClientError("Empty response from Gemini API")

                logger.debug(
                    "Successfully generated content",
                    extra={
                        "extra_fields": {
                            "response_length": len(response_text),
                        }
                    },
                )
                return response_text

            except google_exceptions.DeadlineExceeded as e:
                last_exception = e
                error_msg = f"Request timeout (attempt {attempt}/{self.max_retries})"
                logger.warning(
                    error_msg,
                    extra={
                        "extra_fields": {
                            "error_type": type(e).__name__,
                            "attempt": attempt,
                        }
                    },
                )
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay * attempt)
                else:
                    raise GeminiClientError(
                        f"Request timeout after {self.max_retries} attempts"
                    ) from e

            except google_exceptions.ResourceExhausted as e:
                last_exception = e
                error_str = str(e)
                wait_time = self._parse_retry_time(error_str, default=60.0)
                
                error_msg = (
                    f"Rate limit exceeded (attempt {attempt}/{self.max_retries})"
                )
                logger.warning(
                    error_msg,
                    extra={
                        "extra_fields": {
                            "error_type": type(e).__name__,
                            "attempt": attempt,
                        }
                    },
                )
                if attempt < self.max_retries:
                    logger.info(f"Rate limit hit. Sleeping for {wait_time:.1f}s...")
                    time.sleep(wait_time)
                else:
                    raise GeminiClientError(
                        f"Rate limit exceeded after {self.max_retries} attempts"
                    ) from e

            except google_exceptions.InvalidArgument as e:
                error_msg = f"Invalid request to Gemini API: {e}"
                logger.error(
                    error_msg,
                    extra={"extra_fields": {"error_type": type(e).__name__}},
                )
                raise GeminiClientError(error_msg) from e

            except Exception as e:
                last_exception = e
                # Check if this is a 429 rate limit error (new SDK might use different exception)
                is_rate_limit = False
                error_str = str(e)
                if "429" in error_str or "RESOURCE_EXHAUSTED" in error_str or "quota" in error_str.lower():
                    is_rate_limit = True
                
                error_msg = (
                    f"Unexpected error from Gemini API (attempt {attempt}/{self.max_retries}): {e}"
                )
                logger.warning(
                    error_msg,
                    extra={
                        "extra_fields": {
                            "error_type": type(e).__name__,
                            "attempt": attempt,
                            "is_rate_limit": is_rate_limit,
                        }
                    },
                )
                if attempt < self.max_retries:
                    if is_rate_limit:
                        wait_time = self._parse_retry_time(error_str, default=60.0)
                        logger.info(f"Rate limit detected. Sleeping for {wait_time:.1f}s...")
                    else:
                        wait_time = self.retry_delay * attempt
                    time.sleep(wait_time)
                else:
                    raise GeminiClientError(
                        f"Failed to generate content after {self.max_retries} attempts: {e}"
                    ) from e

        if last_exception:
            raise GeminiClientError(
                f"Failed to generate content after {self.max_retries} attempts"
            ) from last_exception

        raise GeminiClientError("Unexpected error in generate_content")

    def _parse_retry_time(self, error_str: str, default: float = 60.0) -> float:
        """Parse retry time from error message.
        
        Args:
            error_str: Error message string
            default: Default wait time if parsing fails
            
        Returns:
            Wait time in seconds (parsed time + 8 seconds, or default)
        """
        # Look for patterns like "retry in 42s" or "retry in 42.5s"
        pattern = r"retry in ([\d.]+)\s*s"
        match = re.search(pattern, error_str, re.IGNORECASE)
        
        if match:
            try:
                parsed_time = float(match.group(1))
                wait_time = parsed_time + 8.0  # Add 8 seconds buffer
                return wait_time
            except (ValueError, IndexError):
                pass
        
        # If no specific time found but it's a 429, use default
        return default
