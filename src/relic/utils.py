"""Helper functions for file I/O operations with safe read/writes."""

import hashlib
import shutil
from pathlib import Path
from typing import BinaryIO, TextIO

from src.relic.logger import get_logger

logger = get_logger(__name__)


class FileIOError(Exception):
    """Custom exception for file I/O operations."""

    pass


def safe_read_text(
    file_path: Path, encoding: str = "utf-8", errors: str = "strict"
) -> str:
    """Safely read text from a file.

    Args:
        file_path: Path to the file
        encoding: Text encoding (default: utf-8)
        errors: Error handling mode (default: strict)

    Returns:
        File contents as string

    Raises:
        FileIOError: If file cannot be read
    """
    try:
        if not file_path.exists():
            raise FileIOError(f"File does not exist: {file_path}")
        if not file_path.is_file():
            raise FileIOError(f"Path is not a file: {file_path}")
        return file_path.read_text(encoding=encoding, errors=errors)
    except PermissionError as e:
        error_msg = f"Permission denied reading file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e
    except UnicodeDecodeError as e:
        error_msg = f"Unicode decode error reading file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e
    except OSError as e:
        error_msg = f"OS error reading file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e


def safe_read_bytes(file_path: Path) -> bytes:
    """Safely read binary data from a file.

    Args:
        file_path: Path to the file

    Returns:
        File contents as bytes

    Raises:
        FileIOError: If file cannot be read
    """
    try:
        if not file_path.exists():
            raise FileIOError(f"File does not exist: {file_path}")
        if not file_path.is_file():
            raise FileIOError(f"Path is not a file: {file_path}")
        return file_path.read_bytes()
    except PermissionError as e:
        error_msg = f"Permission denied reading file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e
    except OSError as e:
        error_msg = f"OS error reading file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e


def safe_write_text(
    file_path: Path,
    content: str,
    encoding: str = "utf-8",
    create_backup: bool = False,
) -> None:
    """Safely write text to a file.

    Args:
        file_path: Path to the file
        content: Content to write
        encoding: Text encoding (default: utf-8)
        create_backup: Whether to create a backup of existing file

    Raises:
        FileIOError: If file cannot be written
    """
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)

        if create_backup and file_path.exists():
            backup_path = file_path.with_suffix(
                file_path.suffix + ".backup"
            )
            shutil.copy2(file_path, backup_path)
            logger.debug(f"Created backup: {backup_path}")

        # Write to temporary file first, then rename (atomic operation)
        temp_path = file_path.with_suffix(file_path.suffix + ".tmp")
        temp_path.write_text(content, encoding=encoding)
        temp_path.replace(file_path)
        logger.debug(f"Successfully wrote file: {file_path}")
    except PermissionError as e:
        error_msg = f"Permission denied writing file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e
    except OSError as e:
        error_msg = f"OS error writing file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        # Clean up temp file if it exists
        temp_path = file_path.with_suffix(file_path.suffix + ".tmp")
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise FileIOError(error_msg) from e


def safe_write_bytes(
    file_path: Path, content: bytes, create_backup: bool = False
) -> None:
    """Safely write binary data to a file.

    Args:
        file_path: Path to the file
        content: Content to write
        create_backup: Whether to create a backup of existing file

    Raises:
        FileIOError: If file cannot be written
    """
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)

        if create_backup and file_path.exists():
            backup_path = file_path.with_suffix(
                file_path.suffix + ".backup"
            )
            shutil.copy2(file_path, backup_path)
            logger.debug(f"Created backup: {backup_path}")

        # Write to temporary file first, then rename (atomic operation)
        temp_path = file_path.with_suffix(file_path.suffix + ".tmp")
        temp_path.write_bytes(content)
        temp_path.replace(file_path)
        logger.debug(f"Successfully wrote file: {file_path}")
    except PermissionError as e:
        error_msg = f"Permission denied writing file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e
    except OSError as e:
        error_msg = f"OS error writing file: {file_path}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        # Clean up temp file if it exists
        temp_path = file_path.with_suffix(file_path.suffix + ".tmp")
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise FileIOError(error_msg) from e


def safe_copy_file(
    source: Path, destination: Path, create_backup: bool = False
) -> None:
    """Safely copy a file from source to destination.

    Args:
        source: Source file path
        destination: Destination file path
        create_backup: Whether to create a backup of existing destination

    Raises:
        FileIOError: If file cannot be copied
    """
    try:
        if not source.exists():
            raise FileIOError(f"Source file does not exist: {source}")
        if not source.is_file():
            raise FileIOError(f"Source path is not a file: {source}")

        destination.parent.mkdir(parents=True, exist_ok=True)

        if create_backup and destination.exists():
            backup_path = destination.with_suffix(
                destination.suffix + ".backup"
            )
            shutil.copy2(destination, backup_path)
            logger.debug(f"Created backup: {backup_path}")

        shutil.copy2(source, destination)
        logger.debug(f"Successfully copied {source} to {destination}")
    except PermissionError as e:
        error_msg = f"Permission denied copying file: {source} -> {destination}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e
    except OSError as e:
        error_msg = f"OS error copying file: {source} -> {destination}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise FileIOError(error_msg) from e


def compute_file_hash(file_path: Path, algorithm: str = "sha256") -> str:
    """Compute hash of a file.

    Args:
        file_path: Path to the file
        algorithm: Hash algorithm (default: sha256)

    Returns:
        Hexadecimal hash string

    Raises:
        FileIOError: If file cannot be read
        ValueError: If algorithm is not supported
    """
    try:
        hasher = hashlib.new(algorithm)
        content = safe_read_bytes(file_path)
        hasher.update(content)
        return hasher.hexdigest()
    except ValueError as e:
        error_msg = f"Unsupported hash algorithm: {algorithm}"
        logger.error(error_msg, extra={"extra_fields": {"error": str(e)}})
        raise ValueError(error_msg) from e
