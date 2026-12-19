"""The report structure: what the agent submits and what the renderer prints.

Headings, order and layout belong to the renderer. The writer (agent or
template) only fills the text fields, citing fact ids like [F12].
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ChannelNote:
    channel: str
    text: str


@dataclass
class CampaignNote:
    campaign_id: str
    text: str


@dataclass
class Report:
    summary: list[str]
    channels: list[ChannelNote]
    movers_up: list[CampaignNote] = field(default_factory=list)
    movers_down: list[CampaignNote] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)

    def texts(self) -> Iterator[tuple[str, str]]:
        """(section, text) for every text field, in report order."""
        for i, text in enumerate(self.summary):
            yield f"resumo[{i + 1}]", text
        for note in self.channels:
            yield f"canal[{note.channel}]", note.text
        for note in self.movers_up:
            yield f"para_cima[{note.campaign_id}]", note.text
        for note in self.movers_down:
            yield f"para_baixo[{note.campaign_id}]", note.text
        for i, text in enumerate(self.alerts):
            yield f"alertas[{i + 1}]", text
        for i, text in enumerate(self.next_steps):
            yield f"proximos_passos[{i + 1}]", text

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ReportFormatError(ValueError):
    pass


def _str_list(data: dict[str, Any], name: str) -> list[str]:
    value = data.get(name, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ReportFormatError(f"'{name}' deve ser uma lista de textos.")
    return [v.strip() for v in value]


def _notes(data: dict[str, Any], name: str, key: str, cls: type) -> list[Any]:
    value = data.get(name, [])
    if not isinstance(value, list):
        raise ReportFormatError(f"'{name}' deve ser uma lista.")
    out = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get(key), str):
            raise ReportFormatError(f"Cada item de '{name}' precisa de '{key}' e 'text'.")
        if not isinstance(item.get("text"), str):
            raise ReportFormatError(f"Cada item de '{name}' precisa de 'text'.")
        out.append(cls(item[key].strip(), item["text"].strip()))
    return out


def parse_report(data: dict[str, Any]) -> Report:
    """Build a Report from the submit_report tool input."""
    if not isinstance(data, dict):
        raise ReportFormatError("O relatório deve ser um objeto JSON.")
    return Report(
        summary=_str_list(data, "summary"),
        channels=_notes(data, "channels", "channel", ChannelNote),
        movers_up=_notes(data, "movers_up", "campaign_id", CampaignNote),
        movers_down=_notes(data, "movers_down", "campaign_id", CampaignNote),
        alerts=_str_list(data, "alerts"),
        next_steps=_str_list(data, "next_steps"),
    )


_TEXT = {"type": "string"}


def _note_schema(key: str, description: str) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {key: {"type": "string", "description": description}, "text": _TEXT},
            "required": [key, "text"],
            "additionalProperties": False,
        },
    }


SUBMIT_REPORT_TOOL: dict[str, Any] = {
    "name": "submit_report",
    "description": (
        "Envia o relatório final. Chame uma única vez, quando terminar a investigação. O "
        "relatório passa por um validador: se algum número não bater com um fato citado na mesma "
        "frase, você recebe os erros e tem UMA chance de corrigir e reenviar."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "summary": {
                "type": "array",
                "items": _TEXT,
                "description": "Exatamente 3 frases, uma por item, com o essencial da semana.",
            },
            "channels": {
                **_note_schema("channel", "google ou meta"),
                "description": "Um item por canal com dados: o que mudou e por quê.",
            },
            "movers_up": {
                **_note_schema("campaign_id", "id da campanha, ex.: m-0002"),
                "description": "Campanhas que mais puxaram o resultado para cima (até 3).",
            },
            "movers_down": {
                **_note_schema("campaign_id", "id da campanha, ex.: g-0002"),
                "description": "Campanhas que mais puxaram o resultado para baixo (até 3).",
            },
            "alerts": {
                "type": "array",
                "items": _TEXT,
                "description": "Um item por alerta disparado (get_alerts), citando seus fatos.",
            },
            "next_steps": {
                "type": "array",
                "items": _TEXT,
                "description": "De 2 a 4 itens, cada um começando com 'Sugestão:'.",
            },
        },
        "required": ["summary", "channels", "movers_up", "movers_down", "alerts", "next_steps"],
        "additionalProperties": False,
    },
}
