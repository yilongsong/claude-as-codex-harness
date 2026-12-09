"""Model selection and validation from local Codex and harness settings."""

import json
import os
import re
import sys
from collections import defaultdict

from harness import CODEX_HOME, ROOT
from storage import read

SETTINGS = ("model", "effort")
CACHE = CODEX_HOME / "models_cache.json"
CONFIG_LINE = re.compile(r'''^\s*(model|model_reasoning_effort)\s*=\s*("(?:[^"\\]|\\.)*"|'[^']*')\s*(?:#.*)?$''')


def codex_defaults():
    defaults = dict.fromkeys(SETTINGS)
    try:
        with (CODEX_HOME / "config.toml").open() as file:
            for line in file:
                if line.lstrip().startswith("["):
                    break
                if match := CONFIG_LINE.fullmatch(line.rstrip("\n")):
                    key, value = match.groups()
                    defaults["model" if key == "model" else "effort"] = (
                        json.loads(value) if value.startswith('"') else value[1:-1])
    except FileNotFoundError:
        pass
    return defaults


def catalog():
    cache = read(CACHE)
    return None if cache is None else {entry["slug"]: entry for entry in cache["models"]}


def efforts(entry):
    return [level["effort"] for level in entry.get("supported_reasoning_levels", [])]


def validate(models, model, effort):
    if models is None or model is None:
        return
    if model not in models:
        print(f"Warning: model {model!r} is not in the Codex models cache.", file=sys.stderr)
    elif effort is not None and effort not in (valid := efforts(models[model])):
        raise ValueError(f"Model {model!r} does not support effort {effort!r}. Valid efforts: {', '.join(valid) or 'none'}")


def task_settings(args, previous=None):
    config = read(ROOT / "config.json", {})
    presets = config.get("presets", {})
    if args.preset is not None and args.preset not in presets:
        raise ValueError(f"Unknown preset {args.preset!r}. Available presets: {', '.join(sorted(presets)) or 'none'}")
    preset = presets.get(args.preset, {})
    if previous is None:
        env = {key: os.getenv(f"CODEX_TASK_{key.upper()}") or None for key in SETTINGS}
        sources = [config, env]
    else:
        sources = [previous]
    selected = dict.fromkeys(SETTINGS)
    for source in (*sources, preset, vars(args)):
        selected.update({key: source[key] for key in SETTINGS if source.get(key) is not None})

    effective = codex_defaults()
    effective.update({key: value for key, value in selected.items() if value is not None})
    model, models = effective["model"], catalog()
    validate(models, model, selected["effort"])
    if effective["effort"] is None:
        effective["effort"] = (models or {}).get(model, {}).get("default_reasoning_level")
    return selected, effective


def show_models():
    models = catalog()
    if models is None:
        print(f"No Codex models cache at {CACHE}.")
    models = models or {}
    defaults = codex_defaults()
    config = read(ROOT / "config.json", {})
    notes = defaultdict(list)

    def mark(label, settings, fallback=None):
        model = settings.get("model") or fallback
        effort = settings.get("effort")
        notes[model].append(f"{label} ({effort})" if effort else label)

    if any(defaults.values()):
        mark("Codex default", defaults)
    if any(config.get(key) for key in SETTINGS):
        mark("Harness default", config, defaults["model"])
    fallback = os.getenv("CODEX_TASK_MODEL") or config.get("model") or defaults["model"]
    for name, preset in sorted(config.get("presets", {}).items()):
        mark(f"preset {name}", preset, fallback)

    rows = [("Model", "Supported efforts", "Default effort", "Configured selections")]
    for model in sorted(models.keys() | notes.keys(), key=lambda slug: (slug is None, slug or "")):
        entry = models.get(model, {})
        rows.append((model or "—", ", ".join(efforts(entry)) or "—",
                     entry.get("default_reasoning_level") or "—", ", ".join(notes[model])))
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip())
