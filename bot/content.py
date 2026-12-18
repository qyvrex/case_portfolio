"""Загрузка контента из YAML. Чтобы поменять тексты, правь content.yaml, а не код."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CAPTION_LIMIT = 1024  # Telegram: подпись к картинке не длиннее 1024 символов


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    text: str = ""
    url: str | None = None
    url_title: str = "Открыть"


@dataclass(frozen=True)
class Section:
    id: str
    button: str
    text: str
    items: list[Item] = field(default_factory=list)
    links: list[Item] = field(default_factory=list)


@dataclass(frozen=True)
class Content:
    greeting: str
    back_button: str
    contact_button: str | None
    item_contact_button: str | None
    contact_prompt: str
    contact_thanks: str
    sections: list[Section]
    banner: Path | None = None
    description: str | None = None
    short_description: str | None = None
    # кнопки-ссылки внизу главного меню (документы, поддержка): всегда на виду
    menu_links: list[Item] = field(default_factory=list)

    def section(self, section_id: str) -> Section | None:
        return next((s for s in self.sections if s.id == section_id), None)


def _items(raw: list[dict] | None, prefix: str) -> list[Item]:
    return [Item(id=str(r.get("id", f"{prefix}{i}")), **{k: v for k, v in r.items() if k != "id"})
            for i, r in enumerate(raw or [])]


def _banner(value: str | None, base: Path) -> Path | None:
    """Путь к баннеру считается от папки, где лежит content.yaml."""
    if not value:
        return None
    path = (base / value).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Баннер из content.yaml не найден: {path}")
    return path


def _check_caption_lengths(content: Content) -> None:
    """С баннером тексты уходят подписью к фото: длинную подпись Telegram не примет."""
    if content.banner is None:
        return
    texts = {"greeting": content.greeting, "contact_prompt": content.contact_prompt,
             "contact_thanks": content.contact_thanks}
    for s in content.sections:
        texts[f"sections.{s.id}"] = s.text
        for item in s.items:
            texts[f"sections.{s.id}.items.{item.id}"] = f"<b>{item.title}</b>\n\n{item.text}"
    too_long = [name for name, text in texts.items() if len(text) > CAPTION_LIMIT]
    if too_long:
        raise ValueError(f"Тексты длиннее {CAPTION_LIMIT} символов (с баннером так нельзя): {', '.join(too_long)}")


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
    content = Content(
        greeting=data["greeting"],
        back_button=ui.get("back_button", "« Назад"),
        contact_button=ui.get("contact_button"),
        item_contact_button=ui.get("item_contact_button"),
        contact_prompt=ui.get("contact_prompt", "Напиши сообщение, я его получу."),
        contact_thanks=ui.get("contact_thanks", "Спасибо! Сообщение отправлено."),
        sections=sections,
        banner=_banner(data.get("banner"), path.parent),
        description=data.get("description"),
        short_description=data.get("short_description"),
        menu_links=_items(data.get("menu_links"), "m"),
    )
    _check_caption_lengths(content)
    return content
