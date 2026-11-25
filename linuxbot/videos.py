"""Video nuovi dai canali YouTube (sezione ``videos``, azione ``videos``).

Il bot legge il feed pubblico di ogni canale della configurazione e annuncia nel canale IRC i video
usciti da poco che non ha ancora annunciato lì. Senza chiave API: con ``shorts: false`` legge la
playlist dei soli video lunghi ( UULF + l'ID del canale senza UC ), che esclude short e dirette.
Lo stato ( cosa è già stato annunciato, e dove ) sta nel database, se c'è, e regge i riavvii.
"""

from __future__ import annotations

import asyncio
import logging
import time
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING, Any

from .irc import irc_lower
from .news import _when, http_text
from .templates import render

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("linuxbot.videos")

FEED = "https://www.youtube.com/feeds/videos.xml?"
REUSE_SECONDS = 60      # più canali IRC nella stessa attività: i feed si leggono una volta sola
_NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}


def feed_url(channel_id: str, shorts: bool) -> str:
    if shorts:
        return f"{FEED}channel_id={channel_id}"
    return f"{FEED}playlist_id=UULF{channel_id[2:]}"


def parse_videos(xml: str) -> list[dict]:
    """Video di un feed YouTube: id, titolo, canale, data (epoch), dal più recente."""
    root = ET.fromstring(xml.lstrip())
    out = []
    for entry in root.findall("a:entry", _NS):
        vid = (entry.findtext("yt:videoId", "", _NS) or "").strip()
        title = " ".join((entry.findtext("a:title", "", _NS) or "").split())
        if vid and title:
            out.append({"id": vid, "title": title,
                        "channel": (entry.findtext("a:author/a:name", "", _NS) or "").strip(),
                        "ts": _when(entry.findtext("a:published", "", _NS) or ""),
                        "link": f"https://youtu.be/{vid}"})
    return out


class VideosMixin:
    _videos_state: dict   # stato se non c'è un database
    _videos_cache: tuple  # (quando, video letti)

    def _videos_load(self: "Bot") -> dict:
        if self.memory is not None:
            return self.memory.state_get("videos", {}) or {}
        return getattr(self, "_videos_state", {}) or {}

    def _videos_save(self: "Bot", state: dict) -> None:
        if self.memory is not None:
            self.memory.state_set("videos", state)
        else:
            self._videos_state = state

    def _videos_read(self: "Bot") -> list[dict]:
        cfg = self.config.videos
        found = []
        for ch in cfg.channels:
            try:
                items = parse_videos(http_text(feed_url(ch["id"], cfg.shorts), cfg.timeout))
            except Exception as exc:  # rete, 404 ( canale senza video lunghi ), XML rotto
                log.warning("Video: feed del canale %s saltato: %s", ch["id"], exc)
                continue
            found += [{**v, "channel": ch.get("label") or v["channel"]} for v in items]
        return found

    async def _videos_fetch(self: "Bot") -> list[dict]:
        now = self.wallclock()
        cached = getattr(self, "_videos_cache", None)
        if cached and now - cached[0] < REUSE_SECONDS:
            return cached[1]
        items = await asyncio.to_thread(self._videos_read)
        self._videos_cache = (now, items)
        return items

    def _action_videos(self: "Bot", value: Any, ctx: dict) -> None:
        if not self.config.videos.enabled:
            log.warning("Azione videos: la sezione videos non è attiva (videos.enabled)")
            return
        text = value.get("text") if isinstance(value, dict) else None
        target = (self._r(value.get("to"), ctx) if isinstance(value, dict) else "") or ctx["_target"]
        self._spawn(self._videos_post(target, text or self.config.videos.text, ctx))

    async def _videos_post(self: "Bot", target: str, template: str, ctx: dict) -> None:
        if not target:
            return
        try:
            items = await self._videos_fetch()
        except Exception:
            log.exception("Video: errore nella lettura dei feed")
            return
        cfg = self.config.videos
        now = self.wallclock()
        recent = [v for v in items if v["ts"] >= now - cfg.max_age_hours * 3600]
        state = self._videos_load()
        key = irc_lower(target)
        first_time = key not in state
        done = {k: t for k, t in (state.get(key) or {}).items() if now - t < (cfg.max_age_hours + 24) * 3600}
        new = [v for v in recent if v["id"] not in done]
        for v in new:
            done[v["id"]] = now
        state[key] = done
        self._videos_save(state)
        if first_time and not cfg.announce_on_start:
            log.info("Video: primo giro in %s, %d video recenti segnati senza annunciarli", target, len(new))
            return
        for v in sorted(new, key=lambda v: v["ts"]):  # dal più vecchio, come sono usciti
            self.say(target, render(template, {**ctx, **v}))
            log.info("Video annunciato in %s: %s %s", target, v["id"], v["title"])
