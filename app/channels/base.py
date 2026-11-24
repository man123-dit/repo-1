"""Common interface every channel adapter implements (Meta, Twilio, console)."""
from abc import ABC, abstractmethod


class Channel(ABC):
    @abstractmethod
    def send_text(self, to: str, text: str) -> dict: ...

    @abstractmethod
    def send_buttons(self, to: str, body: str, buttons: list[dict]) -> dict:
        """buttons = [{"id": "PRC_YES", "title": "Yes"}, ...]  (max 3, title max 20 chars)"""

    @abstractmethod
    def send_template(self, to: str, name: str, language: str = "en", params: list[str] | None = None) -> dict: ...

    @abstractmethod
    def send_document(self, to: str, link: str, filename: str, caption: str = "") -> dict: ...
