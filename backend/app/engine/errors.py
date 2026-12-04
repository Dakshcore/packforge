"""Exceptions raised by an EngineClient, besides DomainError.

Which exception a failure becomes decides the HTTP answer, so the split matters:

- `app.domain.shared.DomainError(message)`: the engine refused the input
  (TS: `throw new Error(message)`, e.g. "Unknown dieline template: NOPE").
  Routes wrap the call like the TS `invalid()`/`transition()` helpers and
  answer 422/409 with exactly this message. Note the exceptions listed in
  PORTING_NOTES.md ("Prompt 5"): where the TS code does not wrap the call (exports),
  the same error is a 500.
- `AiProviderError`: the AI provider failed while generating. TS answers 502
  with "<what> provider <name> failed: <message>".
- `AiProviderMisconfigured`: the AI settings are unusable. TS throws a plain
  Error outside any helper, so the API answers 500.
- `EngineUnavailable`: the engine could not be asked at all (bridge not
  running, timeout, crash, malformed answer). Not the engine's fault and not
  the user's: let it propagate, the error handler answers 500 and reports it.
"""


class EngineUnavailable(Exception):
    """The engine bridge could not be reached or gave an answer we cannot use."""


class AiProviderMisconfigured(Exception):
    """providerFromEnv refused the AI settings; str(error) is the TS message.

    Example: "AI_PROVIDER must be mock or remote, got flux". The API checks the
    same thing at startup (Settings.ai_provider_problem), so this should only
    happen if the two disagree.
    """


class AiProviderError(Exception):
    """The AI provider failed while generating directions or artwork.

    `provider` is the provider's name (e.g. "mock-procedural-v1",
    "replicate:black-forest-labs/flux-schnell") and `message` the error text.
    The TS API answers 502 "artwork provider <provider> failed: <message>" for
    artwork and "direction provider <provider> failed: <message>" for directions.
    """

    def __init__(self, provider: str, message: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message
