from .base import LLMClient, ModelTurn


def make_client(provider: str, **kw) -> LLMClient:
    if provider == "fake":
        from .fake import FakeClient
        return FakeClient()
    if provider == "gemini":
        from .gemini import GeminiClient
        return GeminiClient(**kw)
    raise ValueError(f"unknown provider {provider!r}")


__all__ = ["LLMClient", "ModelTurn", "make_client"]
