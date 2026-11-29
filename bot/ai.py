"""OpenAI-compatible client for the xAI Grok API."""

import logging

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

from bot.config import Settings

log = logging.getLogger(__name__)

_LENGTH_NOTE = "\n\n（長すぎたのでここで切れています。続きが必要なら「続き」と言ってください。）"


class AIError(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


def finalize_answer(content: str | None, finish_reason: str | None) -> str:
    if content is None or not content.strip():
        raise AIError("返信が空でした。もう一度話しかけてください。")
    text = content.strip()
    if finish_reason == "length":
        text += _LENGTH_NOTE
    return text


class GrokClient:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._client = AsyncOpenAI(
            api_key=settings.xai_api_key,
            base_url=settings.xai_base_url,
            timeout=settings.xai_timeout_seconds,
        )

    async def complete(self, messages: list[dict[str, str]]) -> str:
        try:
            response = await self._client.chat.completions.create(
                model=self._settings.xai_model,
                messages=messages,  # type: ignore[arg-type]
                max_tokens=self._settings.xai_max_tokens,
                temperature=self._settings.xai_temperature,
                extra_body={"reasoning_effort": self._settings.xai_reasoning_effort},
            )
        except APITimeoutError:
            log.warning("Grok API timeout")
            raise AIError("応答がタイムアウトしました。しばらくしてからもう一度試してください。") from None
        except APIStatusError as exc:
            log.warning("Grok API status=%s", exc.status_code)
            raise AIError("AIサービスでエラーが起きました。しばらくしてからもう一度試してください。") from None
        except APIConnectionError:
            log.warning("Grok API connection error")
            raise AIError("AIサービスに接続できませんでした。しばらくしてからもう一度試してください。") from None
        except Exception:
            log.exception("Grok API failed")
            raise AIError("AIサービスでエラーが起きました。しばらくしてからもう一度試してください。") from None

        if not response.choices:
            raise AIError("返信が空でした。もう一度話しかけてください。")
        choice = response.choices[0]
        content = choice.message.content if choice.message else None
        return finalize_answer(content, choice.finish_reason)
