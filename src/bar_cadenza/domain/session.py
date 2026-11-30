"""The game being played. persistence/saves.py stores it at shift boundaries (T011) and when a
visit ends (T013)."""

from dataclasses import dataclass, field
from typing import Literal

Language = Literal["ko", "en"]
LANGUAGES: tuple[Language, ...] = ("ko", "en")


@dataclass
class Session:
    language: Language  # chosen when the new game starts; fixed for the save (D004, B008)
    shift: int = 1
    visited: set[str] = field(default_factory=set)  # encounter IDs of finished visits

    def __post_init__(self) -> None:
        if self.language not in LANGUAGES:
            raise ValueError(f"unsupported language {self.language!r}")
