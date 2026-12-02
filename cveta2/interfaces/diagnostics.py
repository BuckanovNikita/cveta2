"""Sanitized command-line diagnostics."""

from pydantic import ValidationError


def validation_diagnostic(error: ValidationError) -> str:
    """Name each refused field and its rule, never the value that was supplied."""
    fields = "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    )
    return f"Некорректная конфигурация: {fields}. Проверьте YAML и переменные окружения."
