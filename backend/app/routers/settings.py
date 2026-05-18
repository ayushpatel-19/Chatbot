import json
import logging
import os
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from app.auth import require_user, require_admin, TokenData
from app.config import settings as app_settings

router = APIRouter(prefix="/settings", tags=["settings"])
logger = logging.getLogger(__name__)

# /app/data is mounted as a persistent Docker volume (backend_data).
# /tmp is ephemeral — settings saved there are lost on every container restart.
_SETTINGS_FILE = Path(os.getenv("SETTINGS_FILE", "/app/data/settings.json"))

# Ensure the data directory exists (safe even if it already does)
_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)


def _read() -> dict:
    """Read persisted settings, always reflecting the live OLLAMA_MODEL env var."""
    defaults = {
        "ollamaModel":      app_settings.OLLAMA_MODEL,
        "defaultPageSize":  25,
        "queryHistorySize": 50,
    }
    try:
        if _SETTINGS_FILE.exists():
            saved = json.loads(_SETTINGS_FILE.read_text())
            return {**defaults, **saved}
    except Exception as e:
        logger.warning(f"Could not read settings file: {e}")
    return defaults


def _write(data: dict) -> None:
    try:
        _SETTINGS_FILE.write_text(json.dumps(data, indent=2))
    except Exception as e:
        logger.error(f"Could not save settings file: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to save settings: {e}")


class SettingsPayload(BaseModel):
    ollamaModel:      str = app_settings.OLLAMA_MODEL
    defaultPageSize:  int = 25
    queryHistorySize: int = 50


# ── GET /api/settings/models ──────────────────────────────────────────────────

@router.get("/models")
async def list_available_models(_user: TokenData = Depends(require_user)):
    """Fetch models already downloaded in Ollama. Returns [{name, size, active}]."""
    ollama_host = getattr(app_settings, "OLLAMA_HOST", "http://ollama:11434")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{ollama_host}/api/tags")
            resp.raise_for_status()
            raw = resp.json().get("models", [])
    except Exception as e:
        logger.warning(f"Could not reach Ollama for model list: {e}")
        current = os.getenv("OLLAMA_MODEL", app_settings.OLLAMA_MODEL)
        return {"models": [{"name": current, "size": "unknown", "active": True}], "current": current}

    current = _read().get("ollamaModel", os.getenv("OLLAMA_MODEL", ""))

    models = []
    for m in raw:
        name = m.get("name", "")
        size_bytes = m.get("size", 0)
        size_gb = round(size_bytes / 1_073_741_824, 1) if size_bytes else None
        models.append({
            "name":   name,
            "size":   f"{size_gb} GB" if size_gb else "unknown",
            "active": name == current,
        })

    models.sort(key=lambda x: x["name"])
    return {"models": models, "current": current}


# ── GET /api/settings ─────────────────────────────────────────────────────────

@router.get("")
async def get_settings(_user: TokenData = Depends(require_user)):
    return _read()


# ── POST /api/settings ────────────────────────────────────────────────────────

@router.post("")
async def save_settings(
    payload: SettingsPayload,
    _user: TokenData = Depends(require_admin),
):
    """Persist settings and hot-swap the active LLM model — no restart needed."""
    data = payload.model_dump()
    _write(data)

    new_model = data["ollamaModel"]
    try:
        from app.services.llm_service import llm_service
        if llm_service.model != new_model:
            llm_service.swap_model(new_model)
    except Exception as e:
        logger.warning(f"Could not hot-swap model: {e}")

    return {"success": True, "settings": data, "activeModel": new_model}