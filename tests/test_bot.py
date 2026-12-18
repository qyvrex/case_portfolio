"""Проверки без Telegram: контент грузится, тексты влезают в подпись, кнопки и заявка выглядят как задумано."""
from html.parser import HTMLParser
from pathlib import Path

import pytest
from aiogram.types import User

from bot.content import CAPTION_LIMIT, load_content
from bot.handlers.contact import _admin_header
from bot.keyboards import CONTACT_CB, item_menu, main_menu

ROOT = Path(__file__).resolve().parent.parent
CONTENT = load_content(ROOT / "content.yaml")
ALLOWED_TAGS = {"b", "i", "u", "s", "a", "code", "pre", "blockquote", "tg-spoiler"}


class TagChecker(HTMLParser):
    """Telegram отклонит сообщение с неизвестным или незакрытым тегом."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        assert tag in ALLOWED_TAGS, f"Telegram не знает тег <{tag}>"
        self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        assert self.stack and self.stack.pop() == tag, f"тег </{tag}> закрыт не по порядку"


def all_texts() -> dict[str, str]:
    texts = {"greeting": CONTENT.greeting, "contact_prompt": CONTENT.contact_prompt,
             "contact_thanks": CONTENT.contact_thanks}
    for s in CONTENT.sections:
        texts[s.id] = s.text
        for item in s.items:
            texts[f"{s.id}.{item.id}"] = f"<b>{item.title}</b>\n\n{item.text}"
    return texts


def test_banner_exists_and_profile_texts_fit_telegram_limits():
    assert CONTENT.banner is not None and CONTENT.banner.is_file()
    assert CONTENT.description and len(CONTENT.description) <= 512
    assert CONTENT.short_description and len(CONTENT.short_description) <= 120


@pytest.mark.parametrize("name,text", all_texts().items())
def test_every_screen_fits_caption_and_has_valid_html(name, text):
    assert len(text) <= CAPTION_LIMIT, f"{name}: {len(text)} символов"
    checker = TagChecker()
    checker.feed(text)
    assert not checker.stack, f"{name}: не закрыты теги {checker.stack}"


def test_main_menu_is_two_columns_with_wide_contact_row_and_documents():
    rows = main_menu(CONTENT).inline_keyboard
    assert [len(r) for r in rows[:2]] == [2, 2]
    assert len(rows[2]) == 1 and rows[2][0].callback_data == CONTACT_CB
    # Platega требует, чтобы документы были доступны в боте отдельными кнопками
    doc_urls = {b.url for b in rows[3]}
    assert doc_urls == {"https://qyvrex.github.io/terms/", "https://qyvrex.github.io/privacy/"}


def test_services_show_prices():
    services = CONTENT.section("services")
    assert services is not None
    assert all("₽" in item.text for item in services.items)


def test_item_card_offers_contact_button():
    services = CONTENT.section("services")
    rows = item_menu(CONTENT, services, None, "").inline_keyboard
    assert any(b.callback_data == CONTACT_CB for row in rows for b in row)


def test_load_content_rejects_missing_banner(tmp_path):
    (tmp_path / "c.yaml").write_text("banner: nope.png\ngreeting: hi\nsections: []\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        load_content(tmp_path / "c.yaml")


def test_load_content_rejects_text_longer_than_caption(tmp_path):
    (tmp_path / "b.png").write_bytes(b"png")
    long_text = "x" * (CAPTION_LIMIT + 1)
    (tmp_path / "c.yaml").write_text(f"banner: b.png\ngreeting: {long_text}\nsections: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="greeting"):
        load_content(tmp_path / "c.yaml")


def test_admin_header_escapes_name_and_shows_username():
    user = User(id=42, is_bot=False, first_name="<Вася>", username="vasya")
    header = _admin_header(user)
    assert "&lt;Вася&gt;" in header
    assert "@vasya" in header and "<code>42</code>" in header
