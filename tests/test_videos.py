import asyncio
import time
import unittest
from unittest import mock

from linuxbot import videos
from linuxbot.config import ConfigError, parse_config
from tests.helpers import make_bot

NOW = time.time()
CH = "UCkplmjzSIc9iTF0bs0tIiXQ"


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(ts))


def feed(*entries):
    body = "".join(f"""<entry><yt:videoId>{vid}</yt:videoId><title>{title}</title>
<author><name>The Linux Nerd</name></author><published>{iso(ts)}</published></entry>""" for vid, title, ts in entries)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
<title>Videos</title>{body}</feed>"""


VIDEOS = f"""
videos:
  enabled: true
  channels: ["{CH}"]
"""


class ParseTest(unittest.TestCase):
    def test_feed(self):
        (v,) = videos.parse_videos(feed(("abc", "GNU/Linux:  dig", NOW - 60)))
        self.assertEqual((v["id"], v["title"], v["channel"], v["link"]),
                         ("abc", "GNU/Linux: dig", "The Linux Nerd", "https://youtu.be/abc"))
        self.assertAlmostEqual(v["ts"], NOW - 60, delta=2)

    def test_long_videos_playlist(self):
        self.assertTrue(videos.feed_url(CH, False).endswith("playlist_id=UULFkplmjzSIc9iTF0bs0tIiXQ"))
        self.assertTrue(videos.feed_url(CH, True).endswith("channel_id=" + CH))

    def test_config(self):
        base = {"server": {"host": "x"}, "identity": {"nick": "b"}}
        self.assertFalse(parse_config(base).videos.enabled)
        cfg = parse_config({**base, "videos": {"channels": [CH, {"id": CH, "label": "TLN"}]}})
        self.assertEqual(cfg.videos.channels, [{"id": CH, "label": ""}, {"id": CH, "label": "TLN"}])
        for bad in (["@the-linux-nerd"], [{"id": CH, "nome": "x"}], "UC"):
            with self.assertRaises(ConfigError):
                parse_config({**base, "videos": {"channels": bad}})


class ActionTest(unittest.TestCase):
    def setUp(self):
        self.bot = make_bot(VIDEOS)
        self.bot.take()
        self.clock = [NOW]
        self.bot.wallclock = lambda: self.clock[0]
        self.feed = feed(("old", "Vecchio", NOW - 3 * 86400), ("v1", "Primo", NOW - 3600))
        self.reads = []

        def http(url, timeout):
            self.reads.append(url)
            return self.feed
        p = mock.patch.object(videos, "http_text", http)
        p.start()
        self.addCleanup(p.stop)

    def post(self, target="#linux"):
        asyncio.run(self.bot._videos_post(target, self.bot.config.videos.text, {}))
        return self.bot.take()

    def test_first_run_is_silent_then_announces_new(self):
        self.assertEqual(self.post(), [])                      # v1 c'era già quando il bot è partito
        self.clock[0] += 900
        self.feed = feed(("v2", "Secondo", NOW + 800), ("v1", "Primo", NOW - 3600))
        self.assertEqual(self.post(), ["PRIVMSG #linux :🎬 Nuovo video su The Linux Nerd: Secondo 🔗 https://youtu.be/v2"])
        self.clock[0] += 900
        self.assertEqual(self.post(), [])                      # mai due volte

    def test_announce_on_start_and_age(self):
        self.bot.config.videos.announce_on_start = True
        self.assertEqual(self.post(), ["PRIVMSG #linux :🎬 Nuovo video su The Linux Nerd: Primo 🔗 https://youtu.be/v1"])

    def test_each_channel_once_with_one_read(self):
        self.bot.config.videos.announce_on_start = True
        self.post("#linux")
        self.assertEqual(len(self.post("#altro")), 1)
        self.assertEqual(len(self.reads), 1)                   # stessa lettura per i due canali

    def test_feed_error_stays_silent(self):
        def broken(url, timeout):
            raise OSError("rete giù")
        with mock.patch.object(videos, "http_text", broken):
            self.assertEqual(self.post(), [])


if __name__ == "__main__":
    unittest.main()
