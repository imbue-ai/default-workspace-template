"""Regional inference targets for a Bedrock token account, using read-only AWS APIs."""

import json
import re
from pathlib import Path
from typing import Any

import httpx

REGION_PATTERN = re.compile(r"[a-z]{2,4}(?:-[a-z0-9]+)+-[0-9]+")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9._~+/-]+=*")


class BedrockCatalogError(Exception):
    """Safe to display. Never include a credential or an AWS response body."""


def _rows(payload: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = payload.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise BedrockCatalogError("AWS returned an unreadable Bedrock model list. Reopen the picker to retry.")
    return rows


def _page(client: httpx.Client, path: str, params: dict[str, str]) -> dict[str, Any]:
    try:
        response = client.get(path, params=params)
        if response.status_code == 401:
            raise BedrockCatalogError("AWS did not accept the Bedrock token. Check its region and expiration.")
        if response.status_code == 429:
            raise BedrockCatalogError("AWS temporarily limited model discovery. Reopen the picker to retry.")
        if response.status_code == 403:
            raise BedrockCatalogError(
                "AWS denied model discovery. Check the Bedrock token, its region, and permissions for "
                "ListFoundationModels and ListInferenceProfiles."
            )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            return data
    except (httpx.HTTPError, ValueError):
        pass
    raise BedrockCatalogError("Could not read the regional Bedrock catalog. Reopen the picker to retry.")


def regional_targets(client: httpx.Client) -> set[str]:
    """Return direct streaming text models and the IDs of active system inference profiles."""
    direct = _page(client, "/foundation-models", {"byOutputModality": "TEXT", "byInferenceType": "ON_DEMAND"})
    targets = {
        row["modelId"]
        for row in _rows(direct, "modelSummaries")
        if isinstance(row.get("modelId"), str)
        and row.get("responseStreamingSupported") is True
        and "ON_DEMAND" in (row.get("inferenceTypesSupported") or [])
        and "TEXT" in (row.get("outputModalities") or [])
        and ("inputModalities" not in row or "TEXT" in (row.get("inputModalities") or []))
    }
    params = {"type": "SYSTEM_DEFINED", "maxResults": "100"}
    seen: set[str] = set()
    page: dict[str, Any] | None = _page(client, "/inference-profiles", params)
    while page is not None:
        for row in _rows(page, "inferenceProfileSummaries"):
            if row.get("status") == "ACTIVE" and isinstance(row.get("inferenceProfileId"), str):
                targets.add(row["inferenceProfileId"])
        token = page.get("nextToken")
        if token is None:
            page = None
            continue
        if not isinstance(token, str) or not token or token in seen:
            raise BedrockCatalogError("AWS returned an incomplete Bedrock model list. Reopen the picker to retry.")
        seen.add(token)
        page = _page(client, "/inference-profiles", {**params, "nextToken": token})
    return targets


def bedrock_model_ids(config_dir: Path) -> set[str] | None:
    """None leaves other Pi sign-in methods alone. A token account never falls back to all models."""
    try:
        credentials = json.loads((config_dir / "auth.json").read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise BedrockCatalogError("Could not read the Pi account configuration.") from None
    entry = credentials.get("amazon-bedrock") if isinstance(credentials, dict) else None
    if not isinstance(entry, dict) or entry.get("type") != "api_key":
        return None
    settings = entry.get("env")
    region = settings.get("AWS_REGION") if isinstance(settings, dict) else None
    if region is None:
        # Other Pi sign-ins are managed outside Studio.
        return None
    token = entry.get("key")
    if not isinstance(region, str) or not REGION_PATTERN.fullmatch(region):
        raise BedrockCatalogError("The Bedrock account needs a valid AWS region.")
    if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
        raise BedrockCatalogError("The Bedrock account needs a literal API token.")
    domain = "amazonaws.com.cn" if region.startswith("cn-") else "amazonaws.com"
    with httpx.Client(
        base_url=f"https://bedrock.{region}.{domain}",
        headers={"Authorization": f"Bearer {token}"},
        follow_redirects=False,
        timeout=5,
    ) as client:
        return {f"amazon-bedrock/{target}" for target in regional_targets(client)}
