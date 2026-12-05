"""Lossless decision-state projection with narrowly scoped credential redaction.

Display brevity belongs to the answer policy. Budgets, constraints, completed
work, provenance and authorization state remain available to the decision loop.
"""
from __future__ import annotations
from copy import deepcopy
from collections.abc import Mapping

_SECRET_KEYS = frozenset({"api_key", "apikey", "secret_key", "private_key", "password", "passphrase",
                          "access_token", "refresh_token", "authorization_header", "authorization", "x-api-key", "api-key", "client_secret"})
_REDACTED = "[credential redacted]"


def project_facts_for_model(facts):
    def visit(value):
        if isinstance(value, Mapping):
            return {key: _REDACTED if str(key).casefold() in _SECRET_KEYS else visit(item)
                    for key, item in value.items()}
        if isinstance(value, list):
            return [visit(item) for item in value]
        if isinstance(value, tuple):
            return tuple(visit(item) for item in value)
        return deepcopy(value)
    return visit(facts)
