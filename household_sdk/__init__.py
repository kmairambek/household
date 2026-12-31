"""Portable, dependency-light contracts; the server remains the authority."""

from .contracts import ChangeRequest, Operation, Query

__all__ = ["ChangeRequest", "Operation", "Query"]
