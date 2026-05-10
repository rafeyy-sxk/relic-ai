"""OpenAI API client with retry logic and error handling."""

import re
import time
from typing import Optional

import openai
from openai import OpenAI

from src.relic.ai_client import AIClient, AIClientError
from src.relic.logger import get_logger

logger = get_logger(__name__)


class OpenAIClient(AIClient):
    """Client for interacting with OpenAI API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: str = "gpt-4o-mini",
        max_retries: int = 5,
        retry_delay: float = 1.0,
        timeout: float = 60.0,
    ) -> None:
        """Initialize OpenAI client.

        Args:
            api_key: OpenAI API key
            model_name: Model name to use (gpt-4o-mini, gpt-3.5-turbo, etc.)
            max_retries: Maximum number of retry attempts
            retry_delay: Delay between retries in seconds
            timeout: Request timeout in seconds
        """
        if not api_key:
            raise AIClientError(
                "OpenAI API key not provided. Set OPENAI_API_KEY environment variable."
            )

        self.api_key = api_key
        self.model_name = model_name
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.timeout = timeout

        try:
            self.client = OpenAI(api_key=self.api_key, timeout=self.timeout)
            logger.info(
                f"Initialized OpenAI client with model: {model_name}",
                extra={"extra_fields": {"model": model_name}},
            )
        except Exception as e:
            error_msg = f"Failed to initialize OpenAI client: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise AIClientError(error_msg) from e

    def generate_content(
        self, prompt: str, temperature: float = 0.3
    ) -> str:
        """Generate content using OpenAI API with retry logic.

        Args:
            prompt: Input prompt
            temperature: Sampling temperature (0.0-1.0)

        Returns:
            Generated text content

        Raises:
            AIClientError: If generation fails after retries
        """
        # Cooldown period to avoid rate limits
        logger.debug("Cooldown: waiting 2 seconds before API call")
        time.sleep(2)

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

                response = self.client.chat.completions.create(
                    model=self.model_name,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=temperature,
                )

                response_text = response.choices[0].message.content

                if not response_text:
                    raise AIClientError("Empty response from OpenAI API")

                logger.debug(
                    "Successfully generated content",
                    extra={
                        "extra_fields": {
                            "response_length": len(response_text),
                        }
                    },
                )
                return response_text

            except openai.RateLimitError as e:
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
                    raise AIClientError(
                        f"Rate limit exceeded after {self.max_retries} attempts"
                    ) from e

            except openai.APIError as e:
                last_exception = e
                error_str = str(e)
                is_rate_limit = "rate limit" in error_str.lower() or "429" in error_str
                
                error_msg = (
                    f"OpenAI API error (attempt {attempt}/{self.max_retries}): {e}"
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
                    raise AIClientError(
                        f"Failed to generate content after {self.max_retries} attempts: {e}"
                    ) from e

            except Exception as e:
                last_exception = e
                error_str = str(e)
                is_rate_limit = "rate limit" in error_str.lower() or "429" in error_str
                
                error_msg = (
                    f"Unexpected error from OpenAI API (attempt {attempt}/{self.max_retries}): {e}"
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
                    raise AIClientError(
                        f"Failed to generate content after {self.max_retries} attempts: {e}"
                    ) from e

        if last_exception:
            raise AIClientError(
                f"Failed to generate content after {self.max_retries} attempts"
            ) from last_exception

        raise AIClientError("Unexpected error in generate_content")

    def _parse_retry_time(self, error_str: str, default: float = 60.0) -> float:
        """Parse retry time from error message.
        
        Args:
            error_str: Error message string
            default: Default wait time if parsing fails
            
        Returns:
            Wait time in seconds (parsed time + 8 seconds, or default)
        """
        # Look for patterns like "retry in 42s" or "retry after 42 seconds"
        patterns = [
            r"retry in ([\d.]+)\s*s",
            r"retry after ([\d.]+)\s*s",
            r"wait ([\d.]+)\s*s",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, error_str, re.IGNORECASE)
            if match:
                try:
                    parsed_time = float(match.group(1))
                    wait_time = parsed_time + 8.0  # Add 8 seconds buffer
                    return wait_time
                except (ValueError, IndexError):
                    pass
        
        # If no specific time found but it's a rate limit, use default
        return default
