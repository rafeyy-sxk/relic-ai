"""Test generator for creating safety net tests from legacy code."""

import ast
from pathlib import Path
from typing import List

from src.relic.ai_client import AIClient, AIClientError
from src.relic.logger import get_logger

logger = get_logger(__name__)


class TestGeneratorError(Exception):
    """Custom exception for test generation errors."""

    pass


class TestGenerator:
    """Generates pytest test files from legacy code."""

    def __init__(self, ai_client: AIClient) -> None:
        """Initialize test generator.

        Args:
            ai_client: AI client instance (Gemini, OpenAI, etc.)
        """
        self.client = ai_client
        logger.debug("Initialized TestGenerator")

    def _extract_functions_and_classes(
        self, code: str
    ) -> tuple[List[str], List[str]]:
        """Extract function and class names from Python code.

        Args:
            code: Python source code

        Returns:
            Tuple of (function_names, class_names)
        """
        try:
            tree = ast.parse(code)
            functions: List[str] = []
            classes: List[str] = []

            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef):
                    if not any(
                        isinstance(parent, ast.ClassDef)
                        for parent in ast.walk(tree)
                        if hasattr(parent, "body") and node in parent.body
                    ):
                        functions.append(node.name)
                elif isinstance(node, ast.ClassDef):
                    classes.append(node.name)

            return functions, classes
        except SyntaxError as e:
            logger.warning(
                f"Failed to parse code for extraction: {e}",
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            return [], []

    def generate_test_file(
        self, source_file: Path, output_file: Path
    ) -> None:
        """Generate a pytest test file for the given source file.

        Args:
            source_file: Path to source Python file
            output_file: Path to output test file

        Raises:
            TestGeneratorError: If test generation fails
        """
        try:
            from src.relic.utils import safe_read_text

            code = safe_read_text(source_file)
            functions, classes = self._extract_functions_and_classes(code)

            prompt = f"""Generate a comprehensive pytest test file for the following Python code.
The test file should:
1. Test ALL functions and classes, even if they have bugs
2. Preserve the CURRENT behavior (do not fix bugs, just test what exists)
3. Use pytest fixtures where appropriate
4. Include edge cases and error handling
5. Be well-structured and follow pytest best practices

Source code:
```python
{code}
```

Generate ONLY the test file code, no explanations. The test file should be named test_{source_file.stem}.py and should import from the source module.

Test file code:"""

            logger.info(
                f"Generating test file for {source_file}",
                extra={
                    "extra_fields": {
                        "source_file": str(source_file),
                        "output_file": str(output_file),
                        "functions": functions,
                        "classes": classes,
                    }
                },
            )

            test_code = self.client.generate_content(prompt, temperature=0.2)

            # Clean up the response (remove markdown code blocks if present)
            if "```python" in test_code:
                test_code = test_code.split("```python")[1].split("```")[0].strip()
            elif "```" in test_code:
                test_code = test_code.split("```")[1].split("```")[0].strip()

            from src.relic.utils import safe_write_text

            safe_write_text(output_file, test_code)
            logger.info(
                f"Successfully generated test file: {output_file}",
                extra={"extra_fields": {"output_file": str(output_file)}},
            )

        except AIClientError as e:
            error_msg = f"AI API error during test generation: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise TestGeneratorError(error_msg) from e
        except Exception as e:
            error_msg = f"Failed to generate test file: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise TestGeneratorError(error_msg) from e
