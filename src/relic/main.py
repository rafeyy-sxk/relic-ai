"""CLI entry point for Relic."""

from pathlib import Path
from typing import Optional

import typer
from dotenv import find_dotenv, load_dotenv
from typer import Option

# Load .env file before any imports that use config
load_dotenv(find_dotenv())

from src.relic.ai_client import AIClient, AIClientError
from src.relic.config import get_settings
from src.relic.gemini_client import GeminiClient, GeminiClientError
from src.relic.logger import get_logger, setup_logger
from src.relic.ollama_client import OllamaClient
from src.relic.openai_client import OpenAIClient
from src.relic.refactor_engine import RefactorEngine, RefactorEngineError

app = typer.Typer(
    name="relic",
    help="Autonomous legacy code refactoring agent with test-driven safety net",
    add_completion=False,
)

logger = get_logger(__name__)


@app.command()
def refactor(
    file_path: Path = typer.Argument(
        ..., help="Path to legacy Python file to refactor"
    ),
    api_key: str = Option(
        None, "--api-key", "-k", help="Google Gemini API key"
    ),
    model: str = Option(
        "gemini-2.0-flash", "--model", "-m", help="Gemini model name (default: gemini-2.0-flash)"
    ),
    log_level: str = Option(
        "INFO", "--log-level", "-l", help="Logging level"
    ),
    json_logs: bool = Option(
        True, "--json-logs/--no-json-logs", help="Use JSON log format"
    ),
) -> None:
    """Refactor a legacy Python file using test-driven safety net approach."""
    try:
        # Setup logger with CLI options
        setup_logger(
            name="relic",
            level=log_level,
            json_format=json_logs,
        )

        logger.info(
            "Starting Relic refactoring",
            extra={
                "extra_fields": {
                    "file_path": str(file_path),
                    "model": model,
                }
            },
        )

        # Initialize AI client (support multiple providers)
        settings = get_settings()
        ai_client: Optional[AIClient] = None
        
        # Try Ollama first (completely free, local)
        try:
            ai_client = OllamaClient(model_name="llama3.2")
            logger.info("Using Ollama client (100% FREE - local)")
        except AIClientError as e:
            logger.debug(f"Ollama not available: {e}, trying other providers")
        
        # Try OpenAI if Ollama not available
        if not ai_client and settings.openai_api_key:
            try:
                ai_client = OpenAIClient(
                    api_key=settings.openai_api_key,
                    model_name="gpt-4o-mini",  # Free tier friendly
                )
                logger.info("Using OpenAI client")
            except AIClientError as e:
                logger.warning(f"OpenAI client failed: {e}, falling back to Gemini")
        
        # Fallback to Gemini
        if not ai_client:
            try:
                api_key_to_use = api_key or settings.google_api_key
                ai_client = GeminiClient(api_key=api_key_to_use, model_name=model)
                logger.info("Using Gemini client")
            except (GeminiClientError, AIClientError) as e:
                logger.error(f"Failed to initialize AI client: {e}")
                typer.echo(
                    f"Error: {e}\n\n"
                    "💡 **FREE Options:**\n"
                    "1. Install Ollama (100% FREE): https://ollama.ai\n"
                    "   Then run: ollama pull llama3.2\n"
                    "2. Use OpenAI (free $5 credit): Set OPENAI_API_KEY in .env",
                    err=True,
                )
                raise typer.Exit(code=1) from None

        # Initialize refactor engine
        try:
            engine = RefactorEngine(ai_client)
        except RefactorEngineError as e:
            logger.error(f"Failed to initialize refactor engine: {e}")
            typer.echo(f"Error: {e}", err=True)
            raise typer.Exit(code=1) from None

        # Execute refactoring
        try:
            engine.refactor_file(file_path)
            typer.echo(f"✓ Successfully refactored: {file_path}")
            logger.info("Refactoring completed successfully")
        except RefactorEngineError as e:
            logger.error(f"Refactoring failed: {e}")
            typer.echo(f"Error: {e}", err=True)
            raise typer.Exit(code=1) from None

    except KeyboardInterrupt:
        logger.warning("Refactoring interrupted by user")
        typer.echo("\nRefactoring interrupted.", err=True)
        raise typer.Exit(code=130) from None
    except typer.Exit:
        raise
    except Exception as e:
        logger.error(
            f"Unexpected error: {e}",
            extra={"extra_fields": {"error_type": type(e).__name__}},
            exc_info=True,
        )
        typer.echo(f"Unexpected error: {e}", err=True)
        raise typer.Exit(code=1) from None


def main() -> None:
    """Main entry point."""
    app()


if __name__ == "__main__":
    main()
