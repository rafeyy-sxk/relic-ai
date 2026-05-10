"""Ollama API client for local LLM inference (completely free)."""

import time
from typing import Optional

import requests

from src.relic.ai_client import AIClient, AIClientError
from src.relic.logger import get_logger

logger = get_logger(__name__)


class OllamaClient(AIClient):
    """Client for interacting with Ollama (local LLM - completely free)."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model_name: str = "llama3.2",
        max_retries: int = 3,
        retry_delay: float = 2.0,
        timeout: float = 300.0,  # Longer timeout for local inference
    ) -> None:
        """Initialize Ollama client.

        Args:
            base_url: Ollama server URL (default: http://localhost:11434)
            model_name: Model name to use (llama3.2, mistral, codellama, etc.)
            max_retries: Maximum number of retry attempts
            retry_delay: Delay between retries in seconds
            timeout: Request timeout in seconds (longer for local inference)
        """
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.timeout = timeout

        # Check if Ollama is running
        try:
            response = requests.get(
                f"{self.base_url}/api/tags",
                timeout=5,
            )
            if response.status_code != 200:
                raise AIClientError(
                    f"Ollama server not responding at {self.base_url}. "
                    "Please make sure Ollama is installed and running. "
                    "Install from: https://ollama.ai"
                )
            
            # Check if model is available
            available_models = [tag["name"] for tag in response.json().get("models", [])]
            if self.model_name not in available_models:
                logger.warning(
                    f"Model {self.model_name} not found. Available models: {available_models}",
                    extra={"extra_fields": {"available_models": available_models}},
                )
                # Try to pull the model
                logger.info(f"Attempting to pull model {self.model_name}...")
                pull_response = requests.post(
                    f"{self.base_url}/api/pull",
                    json={"name": self.model_name},
                    timeout=600,  # Model download can take time
                )
                if pull_response.status_code != 200:
                    raise AIClientError(
                        f"Model {self.model_name} not available and failed to pull. "
                        f"Available models: {available_models}. "
                        f"Try: ollama pull {self.model_name}"
                    )

            logger.info(
                f"Initialized Ollama client with model: {model_name}",
                extra={"extra_fields": {"model": model_name, "base_url": base_url}},
            )
        except requests.exceptions.ConnectionError:
            raise AIClientError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Please make sure Ollama is installed and running. "
                "Install from: https://ollama.ai"
            )
        except Exception as e:
            error_msg = f"Failed to initialize Ollama client: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise AIClientError(error_msg) from e

    def generate_content(
        self, prompt: str, temperature: float = 0.3
    ) -> str:
        """Generate content using Ollama API with retry logic.

        Args:
            prompt: Input prompt
            temperature: Sampling temperature (0.0-1.0)

        Returns:
            Generated text content

        Raises:
            AIClientError: If generation fails after retries
        """
        last_exception: Optional[Exception] = None

        for attempt in range(1, self.max_retries + 1):
            try:
                logger.debug(
                    f"Generating content with Ollama (attempt {attempt}/{self.max_retries})",
                    extra={
                        "extra_fields": {
                            "attempt": attempt,
                            "max_retries": self.max_retries,
                            "model": self.model_name,
                        }
                    },
                )

                response = requests.post(
                    f"{self.base_url}/api/generate",
                    json={
                        "model": self.model_name,
                        "prompt": prompt,
                        "stream": False,
                        "options": {
                            "temperature": temperature,
                        },
                    },
                    timeout=self.timeout,
                )

                if response.status_code != 200:
                    error_text = response.text
                    raise AIClientError(
                        f"Ollama API returned status {response.status_code}: {error_text}"
                    )

                result = response.json()
                response_text = result.get("response", "")

                if not response_text:
                    raise AIClientError("Empty response from Ollama API")

                logger.debug(
                    "Successfully generated content with Ollama",
                    extra={
                        "extra_fields": {
                            "response_length": len(response_text),
                        }
                    },
                )
                return response_text

            except requests.exceptions.Timeout as e:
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
                    raise AIClientError(
                        f"Request timeout after {self.max_retries} attempts. "
                        "Local inference can be slow. Try a smaller model or increase timeout."
                    ) from e

            except requests.exceptions.ConnectionError as e:
                error_msg = f"Cannot connect to Ollama server: {e}"
                logger.error(
                    error_msg,
                    extra={"extra_fields": {"error_type": type(e).__name__}},
                )
                raise AIClientError(
                    f"Cannot connect to Ollama at {self.base_url}. "
                    "Make sure Ollama is running: ollama serve"
                ) from e

            except Exception as e:
                last_exception = e
                error_msg = (
                    f"Unexpected error from Ollama API (attempt {attempt}/{self.max_retries}): {e}"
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
                    time.sleep(self.retry_delay * attempt)
                else:
                    raise AIClientError(
                        f"Failed to generate content after {self.max_retries} attempts: {e}"
                    ) from e

        if last_exception:
            raise AIClientError(
                f"Failed to generate content after {self.max_retries} attempts"
            ) from last_exception

        raise AIClientError("Unexpected error in generate_content")
