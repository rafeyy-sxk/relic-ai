"""Refactoring engine implementing the safety loop."""

import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import git

from src.relic.ai_client import AIClient, AIClientError
from src.relic.logger import get_logger
from src.relic.test_generator import TestGenerator, TestGeneratorError
from src.relic.utils import FileIOError, safe_read_text, safe_write_text

logger = get_logger(__name__)


class RefactorEngineError(Exception):
    """Custom exception for refactoring engine errors."""

    pass


class RefactorEngine:
    """Main refactoring engine implementing the safety loop."""

    def __init__(
        self,
        ai_client: AIClient,
        repo_path: Optional[Path] = None,
    ) -> None:
        """Initialize refactoring engine.

        Args:
            ai_client: AI client instance (Gemini, OpenAI, etc.)
            repo_path: Path to git repository (defaults to current directory)
        """
        self.client = ai_client
        self.test_generator = TestGenerator(ai_client)
        self.repo_path = repo_path or Path.cwd()
        self.original_branch: Optional[str] = None

        try:
            self.repo = git.Repo(self.repo_path)
            logger.info(
                f"Initialized RefactorEngine with repo: {self.repo_path}",
                extra={"extra_fields": {"repo_path": str(self.repo_path)}},
            )
        except git.exc.InvalidGitRepositoryError as e:
            error_msg = f"Not a valid git repository: {self.repo_path}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e
        except Exception as e:
            error_msg = f"Failed to initialize git repository: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e

    def _run_tests(self, test_file: Path) -> bool:
        """Run pytest tests and return success status.

        Args:
            test_file: Path to test file

        Returns:
            True if all tests pass, False otherwise
        """
        try:
            logger.info(
                f"Running tests: {test_file}",
                extra={"extra_fields": {"test_file": str(test_file)}},
            )

            result = subprocess.run(
                [sys.executable, "-m", "pytest", str(test_file), "-v"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                timeout=300,
            )

            if result.returncode == 0:
                logger.info(
                    "All tests passed",
                    extra={
                        "extra_fields": {
                            "test_file": str(test_file),
                            "stdout": result.stdout,
                        }
                    },
                )
                return True
            else:
                logger.warning(
                    "Tests failed",
                    extra={
                        "extra_fields": {
                            "test_file": str(test_file),
                            "returncode": result.returncode,
                            "stdout": result.stdout,
                            "stderr": result.stderr,
                        }
                    },
                )
                return False

        except subprocess.TimeoutExpired as e:
            error_msg = f"Test execution timeout: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            return False
        except Exception as e:
            error_msg = f"Failed to run tests: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            return False

    def _create_git_branch(self) -> str:
        """Create a new git branch for refactoring.

        Returns:
            Branch name

        Raises:
            RefactorEngineError: If branch creation fails
        """
        try:
            # Store original branch name
            self.original_branch = self.repo.active_branch.name

            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            branch_name = f"relic/refactor-{timestamp}"

            if self.repo.is_dirty():
                error_msg = "Repository has uncommitted changes. Commit or stash them first."
                logger.error(error_msg)
                raise RefactorEngineError(error_msg)

            if branch_name in [head.name for head in self.repo.heads]:
                error_msg = f"Branch {branch_name} already exists"
                logger.error(error_msg)
                raise RefactorEngineError(error_msg)

            self.repo.git.checkout("-b", branch_name)
            logger.info(
                f"Created branch: {branch_name}",
                extra={"extra_fields": {"branch": branch_name}},
            )
            return branch_name

        except git.exc.GitCommandError as e:
            error_msg = f"Git command failed: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e
        except Exception as e:
            error_msg = f"Failed to create git branch: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e

    def _delete_branch(self, branch_name: str) -> None:
        """Delete a git branch and switch back to original branch.

        Args:
            branch_name: Branch name to delete
        """
        try:
            if self.original_branch:
                self.repo.git.checkout(self.original_branch)
                self.repo.git.branch("-D", branch_name)
                logger.info(
                    f"Deleted branch: {branch_name}",
                    extra={"extra_fields": {"branch": branch_name}},
                )
            else:
                logger.warning(
                    f"Original branch not stored, attempting to find default branch",
                    extra={"extra_fields": {"branch": branch_name}},
                )
                # Fallback: try main or master
                for default_branch in ["main", "master"]:
                    if default_branch in [head.name for head in self.repo.heads]:
                        self.repo.git.checkout(default_branch)
                        self.repo.git.branch("-D", branch_name)
                        logger.info(
                            f"Deleted branch: {branch_name}",
                            extra={"extra_fields": {"branch": branch_name}},
                        )
                        return
                logger.error(f"Could not determine branch to return to")
        except Exception as e:
            logger.warning(
                f"Failed to delete branch {branch_name}: {e}",
                extra={
                    "extra_fields": {
                        "branch": branch_name,
                        "error_type": type(e).__name__,
                    }
                },
            )

    def _refactor_code(self, file_path: Path) -> str:
        """Refactor code using Gemini API.

        Args:
            file_path: Path to file to refactor

        Returns:
            Refactored code

        Raises:
            RefactorEngineError: If refactoring fails
        """
        try:
            code = safe_read_text(file_path)

            prompt = f"""Refactor the following Python code to:
1. Add strict type hints to all functions and methods
2. Follow PEP-8 style guidelines
3. Improve code structure and readability
4. Add docstrings where missing
5. Fix import organization

CRITICAL: Do NOT change the logic or behavior. The code must work exactly the same way, just cleaner and better typed.

Source code:
```python
{code}
```

Refactored code (ONLY the code, no explanations):"""

            logger.info(
                f"Refactoring code: {file_path}",
                extra={"extra_fields": {"file_path": str(file_path)}},
            )

            refactored_code = self.client.generate_content(
                prompt, temperature=0.2
            )

            # Clean up the response
            if "```python" in refactored_code:
                refactored_code = (
                    refactored_code.split("```python")[1].split("```")[0].strip()
                )
            elif "```" in refactored_code:
                refactored_code = (
                    refactored_code.split("```")[1].split("```")[0].strip()
                )

            logger.info(
                f"Successfully refactored code: {file_path}",
                extra={"extra_fields": {"file_path": str(file_path)}},
            )
            return refactored_code

        except AIClientError as e:
            error_msg = f"Gemini API error during refactoring: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e
        except FileIOError as e:
            error_msg = f"File I/O error during refactoring: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e
        except Exception as e:
            error_msg = f"Failed to refactor code: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e

    def _commit_changes(self, file_path: Path, branch_name: str) -> None:
        """Commit refactored changes to git.

        Args:
            file_path: Path to refactored file
            branch_name: Branch name

        Raises:
            RefactorEngineError: If commit fails
        """
        try:
            from src.relic.config import get_settings

            settings = get_settings()
            self.repo.index.add([str(file_path)])

            commit_message = f"refactor: Auto-refactor {file_path.name} with Relic\n\n- Added type hints\n- Improved PEP-8 compliance\n- Enhanced code structure"

            commit_kwargs = {}
            if settings.git_user_name:
                commit_kwargs["author"] = git.Actor(
                    settings.git_user_name,
                    settings.git_user_email or "relic@example.com",
                )

            self.repo.index.commit(commit_message, **commit_kwargs)
            logger.info(
                f"Committed changes to {branch_name}",
                extra={
                    "extra_fields": {
                        "branch": branch_name,
                        "file": str(file_path),
                    }
                },
            )

        except git.exc.GitCommandError as e:
            error_msg = f"Git commit failed: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e
        except Exception as e:
            error_msg = f"Failed to commit changes: {e}"
            logger.error(
                error_msg,
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise RefactorEngineError(error_msg) from e

    def refactor_file(self, file_path: Path) -> None:
        """Execute the complete safety loop for a file.

        Args:
            file_path: Path to legacy Python file to refactor

        Raises:
            RefactorEngineError: If refactoring fails at any step
        """
        file_path = file_path.resolve()
        if not file_path.exists():
            raise RefactorEngineError(f"File does not exist: {file_path}")
        if not file_path.is_file():
            raise RefactorEngineError(f"Path is not a file: {file_path}")

        logger.info(
            f"Starting refactoring safety loop for: {file_path}",
            extra={"extra_fields": {"file_path": str(file_path)}},
        )

        # Step 1: Generate safety net tests
        test_file = file_path.parent / f"test_{file_path.stem}.py"
        try:
            self.test_generator.generate_test_file(file_path, test_file)
        except TestGeneratorError as e:
            error_msg = f"Failed to generate safety net tests: {e}"
            logger.error(error_msg)
            raise RefactorEngineError(error_msg) from e

        # Step 2: Run safety net (must pass)
        if not self._run_tests(test_file):
            error_msg = "Safety net tests failed. Aborting refactoring."
            logger.error(error_msg)
            test_file.unlink(missing_ok=True)
            raise RefactorEngineError(error_msg)

        # Step 3: Create git branch
        branch_name: Optional[str] = None
        try:
            branch_name = self._create_git_branch()
        except RefactorEngineError as e:
            test_file.unlink(missing_ok=True)
            raise

        # Step 4: Refactor code
        original_code: Optional[str] = None
        try:
            original_code = safe_read_text(file_path)
            refactored_code = self._refactor_code(file_path)
        except RefactorEngineError as e:
            self._delete_branch(branch_name)
            test_file.unlink(missing_ok=True)
            raise

        # Step 5: Overwrite file and run tests again
        try:
            safe_write_text(file_path, refactored_code, create_backup=True)
        except FileIOError as e:
            error_msg = f"Failed to write refactored code: {e}"
            logger.error(error_msg)
            self._delete_branch(branch_name)
            test_file.unlink(missing_ok=True)
            raise RefactorEngineError(error_msg) from e

        # Step 6: Verify tests still pass
        if not self._run_tests(test_file):
            error_msg = "Tests failed after refactoring. Reverting changes."
            logger.error(error_msg)

            # Revert file
            try:
                safe_write_text(file_path, original_code)
                logger.info(f"Reverted file: {file_path}")
            except FileIOError as revert_error:
                logger.error(
                    f"Failed to revert file: {revert_error}",
                    extra={
                        "extra_fields": {
                            "error_type": type(revert_error).__name__
                        }
                    },
                )

            self._delete_branch(branch_name)
            test_file.unlink(missing_ok=True)
            raise RefactorEngineError(error_msg)

        # Success: Commit changes
        try:
            self._commit_changes(file_path, branch_name)
            logger.info(
                f"Successfully refactored and committed: {file_path}",
                extra={
                    "extra_fields": {
                        "file_path": str(file_path),
                        "branch": branch_name,
                    }
                },
            )
        except RefactorEngineError as e:
            # If commit fails, we still have the refactored code and passing tests
            logger.error(
                f"Refactoring succeeded but commit failed: {e}",
                extra={"extra_fields": {"error_type": type(e).__name__}},
            )
            raise
