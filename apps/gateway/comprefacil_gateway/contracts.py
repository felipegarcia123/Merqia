"""Channel-neutral output blocks; document generation belongs to COMP-S2-008."""

import re
from typing import Literal

from pydantic import BaseModel, Field


class TextBlock(BaseModel):
    kind: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=12000)


class TableBlock(BaseModel):
    kind: Literal["table"] = "table"
    columns: list[str] = Field(min_length=1, max_length=8)
    rows: list[list[str]] = Field(max_length=50)


class DocumentBlock(BaseModel):
    kind: Literal["document"] = "document"
    format: Literal["xlsx", "csv", "pdf"]
    artifact_id: str
    title: str


class ImageBlock(BaseModel):
    kind: Literal["image", "chart"]
    artifact_id: str
    alt_text: str


class NotificationBlock(BaseModel):
    kind: Literal["notification"] = "notification"
    category: str
    priority: Literal["low", "medium", "high", "critical"]
    text: str


ChannelBlock = TextBlock | TableBlock | DocumentBlock | ImageBlock | NotificationBlock


class ChannelResponse(BaseModel):
    blocks: list[ChannelBlock] = Field(min_length=1, max_length=30)
    model_calls: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    limitations: list[str] = Field(default_factory=list, max_length=20)


def _cells(line: str) -> list[str]:
    return [item.strip() for item in line.strip().strip("|").split("|")]


def _divider(line: str) -> bool:
    return line.strip().startswith("|") and all(re.fullmatch(r":?-{3,}:?", cell)
        for cell in _cells(line))


def from_agent(payload: dict) -> ChannelResponse:
    """Adapt the existing agent response without rerunning commercial logic."""
    raw_answer = str(payload["answer"])
    answer = raw_answer[:12000]
    lines = answer.splitlines()
    blocks: list[ChannelBlock] = []
    text: list[str] = []
    index = 0
    while index < len(lines):
        if lines[index].strip().startswith("|") and index + 1 < len(lines) and _divider(lines[index + 1]):
            if text and "\n".join(text).strip():
                blocks.append(TextBlock(text="\n".join(text).strip()))
            text = []
            columns = _cells(lines[index])
            index += 2
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|") and len(rows) < 50:
                row = _cells(lines[index])
                rows.append((row + [""] * len(columns))[:len(columns)])
                index += 1
            blocks.append(TableBlock(columns=columns[:8], rows=[row[:8] for row in rows]))
            continue
        text.append(lines[index])
        index += 1
    if text and "\n".join(text).strip():
        blocks.append(TextBlock(text="\n".join(text).strip()))
    if not blocks:
        blocks.append(TextBlock(text="No hay respuesta verificable para esta consulta."))
    usage = payload.get("usage") or {}
    limitations = list(payload.get("limitations") or [])
    if len(raw_answer) > len(answer):
        limitations.append("Respuesta reducida para este canal; solicita una parte específica.")
    return ChannelResponse(blocks=blocks, model_calls=int(usage.get("model_calls", 0)),
        total_tokens=int(usage.get("total_tokens", 0)), limitations=limitations[:20])


def whatsapp_text(reply: ChannelResponse) -> str:
    """Render one bounded service message; artifact blocks require COMP-S2-008."""
    lines: list[str] = []
    for block in reply.blocks:
        if isinstance(block, TextBlock):
            lines.append(re.sub(r"(?m)^#{1,3}\s+([^\n]+)", r"*\1*", block.text).replace("**", "*"))
        elif isinstance(block, TableBlock):
            for row in block.rows:
                lines.append(" • ".join(f"{name}: {value}" for name, value in zip(block.columns, row)))
        elif isinstance(block, NotificationBlock):
            lines.append(f"{block.category}: {block.text}")
        else:
            raise ValueError("Artifact delivery is reserved for COMP-S2-008")
    if reply.limitations:
        lines.append("Limitaciones: " + "; ".join(reply.limitations[:3]))
    body = "\n".join(lines).strip()
    if len(body) > 4096:
        body = body[:4040].rsplit("\n", 1)[0] + "\n[Respuesta abreviada; consulta por partes.]"
    return body
