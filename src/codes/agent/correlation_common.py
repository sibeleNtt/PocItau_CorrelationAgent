import json
from datetime import datetime, timezone
from typing import Any, Optional, Protocol, TypeVar

from pydantic import BaseModel

from utils.llm import criar_bedrock_llm


ModelT = TypeVar("ModelT", bound=BaseModel)


class StructuredLLM(Protocol):
    def with_structured_output(self, schema: type[BaseModel]) -> Any: ...


def criar_llm() -> StructuredLLM:
    return criar_bedrock_llm()


def invocar_estruturado(
    system_prompt: str,
    payload: dict[str, Any],
    schema: type[ModelT],
    llm: Optional[StructuredLLM] = None,
) -> ModelT:
    structured = (llm or criar_llm()).with_structured_output(schema)
    result = structured.invoke([
        ("system", system_prompt),
        ("human", json.dumps(payload, ensure_ascii=False, default=str)),
    ])
    if result is None:
        raise RuntimeError("A LLM não retornou resposta estruturada.")
    if isinstance(result, schema):
        return result
    return schema.model_validate(result)


def parse_datetime(value: Any) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)

