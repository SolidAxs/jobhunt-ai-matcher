"""Puerto base para proveedores LLM con salida estructurada."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Generic, TypeVar

from pydantic import BaseModel

from app.core.config import LLMProviderType

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class LLMResult(Generic[T]):
    data: T
    provider: LLMProviderType
    model: str


class BaseLLMProvider(ABC):
    provider_name: LLMProviderType
    default_model: str = ""

    @abstractmethod
    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model: str | None = None,
        temperature: float = 0.2,
    ) -> LLMResult[T]:
        """Genera una respuesta estructurada y validada contra response_model."""
