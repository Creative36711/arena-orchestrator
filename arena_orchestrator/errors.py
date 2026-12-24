"""Отказы, понятные владельцу. Состояние не изменено при любом, кроме ``UnconfirmedWriteError``."""

from __future__ import annotations


class OrchestratorError(Exception):
    """Общий отказ программы."""


class ValidationError(OrchestratorError):
    """Неверный формат или значение ввода."""


class StateError(OrchestratorError):
    """Операция недопустима в текущем состоянии процесса."""


class ConcurrencyError(OrchestratorError):
    """База занята другой операцией; команду можно повторить."""


class DatabaseFileError(OrchestratorError):
    """Файл базы отсутствует, чужой, повреждён или требует миграции."""


class UnconfirmedWriteError(OrchestratorError):
    """Сбой при завершении записи: SQLite не гарантирует, что изменений нет."""
