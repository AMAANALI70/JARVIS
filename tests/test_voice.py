"""Voice vs screen: only the <say> line is spoken (in its mood), even when tags arrive split across tokens;
instant commands get a person's answer, not the screen text read out. Offline: synthesis is stubbed."""
import asyncio
import unittest
from unittest import mock

from jarvis.agent import reflex
from jarvis.voice import speech, tts


def run_stream(chunks, resets=()):
    """Feed chunks through a SpeechStream; return [(text, mood)] in the order it would be spoken."""
    said = []

    async def fake_synth(text, mood=None):
        return f"{mood}|{text}".encode()

    async def play(audio, text):
        mood, _, t = audio.decode().partition("|")
        said.append((t, None if mood == "None" else mood))

    async def main():
        with mock.patch.object(tts, "synthesize_clean", fake_synth):
            s = speech.SpeechStream(play, lambda: True)
            for i, c in enumerate(chunks):
                if i in resets:
                    s.discard_unspoken()
                s.feed(c)
                await asyncio.sleep(0)
            s.finish()
            await s.player

    asyncio.run(main())
    return said


class SpokenLine(unittest.TestCase):
    def test_only_the_say_part_is_spoken_even_when_split(self):
        chunks = ["<sa", 'y mood="cheer', 'ful">Good news, the EMI comes to ab', "out 15,900 a month.</s", "ay>\n",
                  "**₹15,899.87/month** for 36 months.\n", "| a | b |\n|---|---|\n", "Total paid ₹5,72,395."]
        self.assertEqual(run_stream(chunks), [("Good news, the EMI comes to about 15,900 a month.", "cheerful")])

    def test_several_sentences_and_pauses(self):
        said = run_stream(['<say mood="calm">Right, done. I\'ve saved it… ', "and opened it for you.</say>", "\nC:\\path"])
        self.assertEqual([t for t, _ in said], ["Right, done.", "I've saved it… and opened it for you."])

    def test_spoken_line_before_a_tool_then_the_answer(self):
        said = run_stream(["<say>Let me check.</say>", '<say mood="cheerful">It is sunny today.</say>', "\n- 29°C"],
                          resets={1})
        self.assertEqual(said, [("Let me check.", None), ("It is sunny today.", "cheerful")])

    def test_no_tags_falls_back_to_prose(self):
        said = run_stream(["Sorry, the cloud brain is busy. ", "Try again in a minute.\n", "```\ntrace\n```"])
        self.assertEqual([t for t, _ in said], ["Sorry, the cloud brain is busy.", "Try again in a minute."])

    def test_unclosed_say_is_still_spoken(self):
        self.assertEqual(run_stream(['<say mood="sympathetic">That sounds rough, I\'m sorry.']),
                         [("That sounds rough, I'm sorry.", "sympathetic")])

    def test_reply_helpers(self):
        r = '<say mood="serious">Careful, that deletes everything.</say>\n**12 files** in D:\\old'
        self.assertEqual(speech.spoken_part(r), ("Careful, that deletes everything.", "serious"))
        self.assertEqual(speech.display_text(r), "Careful, that deletes everything.\n\n**12 files** in D:\\old")
        self.assertEqual(speech.spoken_part("Plain reply."), ("Plain reply.", None))

    def test_a_dropped_synthesis_is_retried(self):
        calls = []

        async def flaky(text, mood=None):
            calls.append(text)
            if len(calls) == 1:
                raise ConnectionError("service hiccup")
            return b"mp3"

        with mock.patch.object(tts, "synthesize_edge", flaky):
            self.assertEqual(asyncio.run(tts.synthesize_clean("Hello there.")), b"mp3")
        self.assertEqual(len(calls), 2)

    def test_tts_never_reads_tags_and_moods_map_to_prosody(self):
        self.assertEqual(tts.clean_for_speech('<say mood="calm">Hi there.</say>'), "Hi there.")
        self.assertEqual(tts.prosody("cheerful"), ("+9%", "+3Hz"))
        self.assertEqual(tts.prosody("made-up"), tts.prosody("neutral"))
        self.assertEqual(tts.prosody(None), tts.prosody("neutral"))


class InstantReplies(unittest.TestCase):
    def reply(self, text, results):
        d = reflex.decide(text)
        self.assertIsNotNone(d, text)
        return reflex.reply_text(d, results), d

    def test_maths_is_answered_not_recited(self):
        out, _ = self.reply("what's 15% of 2,400", ["(15/100)*2400 = 360"])
        say, mood = speech.spoken_part(out)
        self.assertIn(say, {"That's 360.", "That comes to 360.", "It's 360."})
        self.assertTrue(out.endswith("15% of 2,400 = 360"))  # the exact working stays on screen
        out, _ = self.reply("sqrt 2", ["sqrt(2) = 1.414213562"])
        self.assertIn("about 1.41", speech.spoken_part(out)[0])

    def test_conversion_and_dates(self):
        out, _ = self.reply("convert 100 f to c", ["100 °F = 37.7778 °C"])
        self.assertEqual(speech.spoken_part(out)[0], "That's about 37.8 degrees Celsius.")
        out, _ = self.reply("how many days until christmas", ["From Thu 19 Nov 2026 to Fri 25 Dec 2026: 36 days (5 weeks 1 day)."])
        self.assertEqual(speech.spoken_part(out), ("Christmas is 36 days away, just over 5 weeks.", "cheerful"))

    def test_weather_sounds_like_a_person(self):
        d = reflex.Decision("weather", 0.95, [reflex.Step("weather", {"place": "hubli"})])
        res = ["Hubballi, Karnataka, India: now 29.0°C (feels 26.4°C), clear sky, humidity 22%, wind 13.6 km/h.\n"
               "Today: overcast, 19.4–29.4°C, 0% chance of rain.\nTomorrow: clear sky, 18–30°C, 55% chance of rain."]
        say, mood = speech.spoken_part(reflex.reply_text(d, res))
        self.assertEqual(say, "It's 29 degrees and clear in Hubballi right now, though it feels more like 26. "
                              "Today tops out around 29, with no rain expected.")
        self.assertEqual(mood, "cheerful")

    def test_failures_sound_apologetic(self):
        d = reflex.Decision("open_app", 0.97, [reflex.Step("open_app", {"name": "zz"})], "Opening zz.")
        say, mood = speech.spoken_part(reflex.reply_text(d, ["Could not find an application called 'zz'."]))
        self.assertEqual(mood, "apologetic")


if __name__ == "__main__":
    unittest.main()
