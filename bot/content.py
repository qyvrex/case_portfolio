"""Загрузка контента из YAML. Чтобы поменять тексты, правь content.yaml, а не код."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Item:
    id: str
    title: str
    text: str = ""
    url: str | None = None
    url_title: str = "Открыть"


@dataclass
class Section:
    id: str
    button: str
    text: str
    items: list[Item] = field(default_factory=list)
    links: list[Item] = field(default_factory=list)


@dataclass
class Content:
    greeting: str
    back_button: str
    contact_button: str | None
    contact_prompt: str
    contact_thanks: str
    sections: list[Section]

    def section(self, section_id: str) -> Section | None:
        return next((s for s in self.sections if s.id == section_id), None)


def _items(raw: list[dict] | None, prefix: str) -> list[Item]:
    return [Item(id=str(r.get("id", f"{prefix}{i}")), **{k: v for k, v in r.items() if k != "id"})
            for i, r in enumerate(raw or [])]


def load_content(path: Path) -> Content:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    sections = [
        Section(
            id=s["id"],
            button=s["button"],
            text=s.get("text", ""),
            items=_items(s.get("items"), "i"),
            links=_items(s.get("links"), "l"),
        )
        for s in data["sections"]
    ]
    ui = data.get("ui", {})
    return Content(
        greeting=data["greeting"],
        back_button=ui.get("back_button", "« Назад"),
        contact_button=ui.get("contact_button"),
        contact_prompt=ui.get("contact_prompt", "Напиши сообщение, я его получу."),
        contact_thanks=ui.get("contact_thanks", "Спасибо! Сообщение отправлено."),
        sections=sections,
    )
