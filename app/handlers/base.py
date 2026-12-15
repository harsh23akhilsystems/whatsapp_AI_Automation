"""IntentHandler: one class per intent. The handler declares how it is recognised (cues, priority)
and how it answers. Adding an intent = a new handler class + @register; the router is untouched."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from app.domain.models import Question, Reply, TurnContext


class IntentHandler(ABC):
    name: ClassVar[str]
    cues: ClassVar[tuple[str, ...]] = ()       # phrases in any language (matched after normalisation)
    priority: ClassVar[int] = 30               # wins when several intents' cues appear
    needs_tests: ClassVar[bool] = False        # answer is about specific tests (else whole report)
    whole_message: ClassVar[bool] = False      # cue must be (almost) the whole message, e.g. "hi"
    uses_llm: ClassVar[bool] = False

    @abstractmethod
    async def handle(self, ctx: TurnContext, q: Question) -> Reply: ...
