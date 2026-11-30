"""Il warrant canary di Riseup ( azione ``canary`` ).

Il bot scarica https://riseup.net/canary, estrae il blocco firmato, verifica la firma con la
chiave di Riseup ( impronta fissata qui, non quella che dice la pagina ) e confronta la data della
firma con le scadenze dichiarate: il primo di febbraio, maggio, agosto e novembre. Rifirmano di
solito con qualche giorno di ritardo, quindi c'è una tolleranza ( 14 giorni ).
Serve ``gpg``; la chiave sta in un portachiavi suo, scaricato la prima volta da keys.openpgp.org.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import html
import logging
import os
import re
import subprocess
from typing import TYPE_CHECKING, Any

from .news import http_text

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("linuxbot.canary")

URL = "https://riseup.net/canary"
FINGERPRINT = "4E0791268F7C67EABE88F1B03043E2B7139A768E"   # Riseup Networks <collective@riseup.net>
KEYSERVER = "hkps://keys.openpgp.org"
GNUPGHOME = os.path.expanduser("~/.cache/linuxbot/canary-gnupg")
MONTHS = (2, 5, 8, 11)
TOLERANCE_DAYS = 14
REUSE_SECONDS = 600     # un !canary ripetuto non riscarica la pagina
BEGIN, END = "-----BEGIN PGP SIGNED MESSAGE-----", "-----END PGP SIGNATURE-----"


def last_deadline(today: dt.date) -> dt.date:
    """L'ultima scadenza di rinnovo passata ( o di oggi )."""
    for year in (today.year, today.year - 1):
        for month in reversed(MONTHS):
            d = dt.date(year, month, 1)
            if d <= today:
                return d
    raise AssertionError


def signed_block(page: str) -> str | None:
    text = html.unescape(re.sub(r"<[^>]+>", "", page))
    i, j = text.find(BEGIN), text.find(END)
    if i < 0 or j < 0:
        return None
    return text[i:j + len(END)] + "\n"


def gpg(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["gpg", "--homedir", GNUPGHOME, "--batch", *args], input=stdin,
                          capture_output=True, text=True, timeout=60, env={**os.environ, "LC_ALL": "C"})


def verify(block: str) -> dt.date | None:
    """La data della firma, se la firma è valida e della chiave di Riseup; altrimenti None."""
    os.makedirs(GNUPGHOME, mode=0o700, exist_ok=True)
    if gpg("--list-keys", FINGERPRINT).returncode:
        gpg("--keyserver", KEYSERVER, "--recv-keys", FINGERPRINT)
    v = gpg("--status-fd", "1", "--verify", stdin=block)
    m = re.search(r"^\[GNUPG:\] VALIDSIG (\w+) \S+ (\d+)", v.stdout, re.M)
    if not m or m.group(1) != FINGERPRINT:
        log.warning("Canary: firma non valida: %s", v.stderr.strip())
        return None
    return dt.datetime.fromtimestamp(int(m.group(2))).date()


def judge(signed: dt.date | None, today: dt.date, tolerance: int = TOLERANCE_DAYS) -> tuple[bool, str]:
    """( tutto bene?, la riga per il canale ) dalla data della firma."""
    if signed is None:
        return False, f"⚠ Canary di Riseup: firma assente o non valida! Controllate a mano: {URL}"
    due = last_deadline(today)
    head = f"Canary di Riseup: firma valida, apposta il {signed:%d/%m/%Y}"
    if signed >= due - dt.timedelta(days=7):
        return True, f"🐤 {head}: rinnovo del {due:%d/%m/%Y} presente ✅ {URL}"
    late = (today - due).days
    if late <= tolerance:
        return True, (f"🐤 {head}: il rinnovo del {due:%d/%m/%Y} manca da {late} giorni, "
                      f"ancora nella tolleranza di {tolerance} ✅ {URL}")
    return False, f"⚠ {head}: doveva essere rifirmato il {due:%d/%m/%Y}, {late} giorni fa! {URL}"


def check(today: dt.date | None = None) -> tuple[bool, str]:
    block = signed_block(http_text(URL, 30))
    if block is None:
        return False, f"⚠ Canary di Riseup: nella pagina non c'è più il blocco firmato! {URL}"
    return judge(verify(block), today or dt.date.today())


class CanaryMixin:
    _canary_cache: tuple  # (quando, riga)

    def _action_canary(self: "Bot", value: Any, ctx: dict) -> None:
        target = (self._r(value.get("to"), ctx) if isinstance(value, dict) else "") or ctx["_target"]
        self._spawn(self._canary_post(target))

    async def _canary_post(self: "Bot", target: str) -> None:
        if not target:
            return
        now = self.wallclock()
        cached = getattr(self, "_canary_cache", None)
        if cached and now - cached[0] < REUSE_SECONDS:
            line = cached[1]
        else:
            try:
                ok, line = await asyncio.to_thread(check)
            except Exception as exc:  # rete, gpg assente
                log.warning("Canary: controllo non riuscito: %s", exc)
                self.say(target, f"Canary di Riseup: non riesco a controllarlo adesso ( {exc} ). {URL}")
                return
            self._canary_cache = (now, line)
            log.log(logging.INFO if ok else logging.WARNING, "Canary: %s", line)
        self.say(target, line)
