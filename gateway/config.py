import os
from hashlib import sha256
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, TypeAdapter


class Team(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    keys: list[Annotated[SecretStr, Field(min_length=24)]] = Field(min_length=1)
    budget: int = Field(ge=0, le=10**16)
    burst: int = Field(ge=1, le=100000)
    refill: float = Field(ge=0.0001, le=100000)


def digest(key):
    return sha256(key.encode()).digest()


class Provider(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    name: str
    url: HttpUrl
    model: str = Field(min_length=1)
    key: SecretStr | None = None
    input_rate: int = Field(ge=0, le=10**7)
    output_rate: int = Field(ge=0, le=10**7)

    def cost(self, prompt, completion):
        return prompt * self.input_rate + completion * self.output_rate


def settings():
    teams = TypeAdapter(list[Team]).validate_json(os.environ["TEAMS_JSON"])
    keys = {digest(k.get_secret_value()): t for t in teams for k in t.keys}
    if (
        not teams
        or len(keys) != sum(len(t.keys) for t in teams)
        or len({t.name for t in teams}) != len(teams)
    ):
        raise ValueError("Expected unique teams and keys")
    providers = [
        Provider(
            name=os.getenv("LOCAL_ENGINE", "ollama"),
            url=os.getenv("OLLAMA_URL", "http://localhost:11434/v1"),
            model=os.getenv("OLLAMA_MODEL", "qwen2.5:0.5b"),
            input_rate=os.getenv("OLLAMA_INPUT", "0"),
            output_rate=os.getenv("OLLAMA_OUTPUT", "0"),
        )
    ]
    if key := os.getenv("DEEPSEEK_API_KEY"):
        providers.append(
            Provider(
                name="deepseek",
                url="https://api.deepseek.com",
                model=os.environ["DEEPSEEK_MODEL"],
                key=key,
                input_rate=os.environ["DEEPSEEK_INPUT"],
                output_rate=os.environ["DEEPSEEK_OUTPUT"],
            )
        )
    return keys, providers
