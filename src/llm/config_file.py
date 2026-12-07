import json
from pathlib import Path
from typing import Any


def load_llm_config(path: str | Path | None) -> dict[str, Any]:
    if not path:
        return {}

    config_path = Path(path)
    if not config_path.exists():
        return {}

    if config_path.suffix.lower() == ".json":
        return json.loads(config_path.read_text(encoding="utf-8"))

    if config_path.suffix.lower() in {".yaml", ".yml"}:
        import yaml

        return yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}

    raise ValueError(f"Unsupported LLM config file: {config_path}")


def resolve_temperature(config: dict[str, Any], model: str, fallback: float) -> float | None:
    """Return the temperature to send, or ``None`` to omit the parameter.

    Reasoning models (gpt-5-nano, gpt-5.6-luna, ...) reject every explicit
    temperature, including the ``0`` this project wants everywhere else::

        400 Unsupported value: 'temperature' does not support 0.0 with this
            model. Only the default (1) value is supported.

    The whole request fails, and the message surfaces as a generic provider
    error, so the cause reads like a bad API key rather than one bad parameter.
    Mapping such a model to ``null`` in ``config/llm.yaml`` drops the field.

    A scalar ``temperature:`` keeps working unchanged.
    """

    configured = config.get("temperature", fallback)
    if not isinstance(configured, dict):
        return None if configured is None else float(configured)
    value = configured.get(model, configured.get("default", fallback))
    return None if value is None else float(value)
