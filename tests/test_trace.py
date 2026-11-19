"""The pipeline tracer: stages, routes, latency breakdown and persistence, driven by the same events the hub
broadcasts. Offline; uses a temp log file."""
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from jarvis.trace import Tracer


class Collect:
    def __init__(self):
        self.sent = []

    def __call__(self, payload):
        self.sent.append(payload["turn"])


class TracerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out = Collect()
        self.tr = Tracer(self.out, self.tmp / "trace.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def typed(self, text):
        t = self.tr.begin("typed")
        self.tr.mark("trigger", "done", how="typed")
        for sid in ("verify", "record", "stt"):
            self.tr.mark(sid, "skipped")
        self.tr.set_mark("quiet", time.time())
        self.tr.observe("user", {"text": text})
        return t

    def test_instant_turn(self):
        t = self.typed("what's 15% of 2,400")
        self.tr.observe("brain", {"label": "reflex · calculate · 0.97", "where": "reflex", "confidence": 0.97})
        self.tr.observe("tool_start", {"id": "rx1", "name": "calculate", "args": {}, "risk": "safe"})
        self.tr.observe("tool_end", {"id": "rx1", "name": "calculate", "ok": True, "result": "= 360"})
        self.tr.observe("final", {"text": '<say mood="neutral">It\'s 360.</say>\n15% of 2,400 = 360'})
        self.tr.mark("tts", "live", at="tts_start")
        time.sleep(0.01)
        self.tr.observe("audio", {"mp3": "x"})
        self.tr.heard()
        self.tr.end("answered")
        d = self.out.sent[-1]
        self.assertTrue(d["done"])
        self.assertEqual(d["route"], "reflex")
        self.assertEqual(d["outcome"], "instant")
        self.assertEqual(d["said"], "It's 360.")
        self.assertEqual(d["mood"], "neutral")
        st = {k: v["status"] for k, v in d["stages"].items()}
        self.assertEqual(st["reflex"], "done")
        self.assertEqual(st["skill"], "skipped")
        self.assertEqual(st["llm"], "skipped")
        self.assertEqual(st["tools"], "done")
        self.assertEqual(st["heard"], "done")
        self.assertEqual(d["stages"]["reflex"]["detail"]["intent"], "calculate")
        lat = d["latency"]
        self.assertEqual(lat["via"], "heard")
        self.assertEqual([s["name"] for s in lat["segments"] if s["ms"] >= 0][:1], ["think"])
        self.assertLessEqual(abs(sum(s["ms"] for s in lat["segments"]) - lat["total"]), 2)

    def test_ai_turn_with_skill_approval_and_rate_limit(self):
        self.typed("research vector databases and save it")
        self.tr.observe("activity", {"kind": "info", "text": "Using skill: Web Research"})
        self.tr.observe("activity", {"kind": "info", "text": "14 tools in scope"})
        self.tr.observe("brain", {"label": "cloud:openai/gpt-oss-120b", "where": "cloud"})
        self.tr.observe("thinking", {"step": 1})
        self.tr.observe("token", {"text": "<say>"})
        self.tr.observe("token_reset", {})
        self.tr.observe("tool_start", {"id": "c1", "name": "research", "args": {}, "risk": "safe"})
        self.tr.observe("tool_end", {"id": "c1", "name": "research", "ok": True, "result": "digest"})
        self.tr.observe("ratelimit", {"seconds": 12})
        self.tr.observe("thinking", {"step": 2})
        self.tr.observe("confirm", {"id": "k", "tool": "brain_write", "args": {}, "reason": "web content"})
        self.tr.observe("tool_start", {"id": "c2", "name": "brain_write", "args": {}, "risk": "confirm"})
        self.tr.observe("tool_end", {"id": "c2", "name": "brain_write", "ok": False, "result": "Declined by user"})
        self.tr.observe("thinking", {"step": 3})
        self.tr.observe("final", {"text": '<say mood="calm">Here is what I found.</say>\n| table |'})
        self.tr.end("answered")
        d = self.out.sent[-1]
        st = {k: v["status"] for k, v in d["stages"].items()}
        self.assertEqual((st["reflex"], st["skill"], st["router"], st["llm"]), ("done", "done", "done", "done"))
        self.assertFalse(d["stages"]["reflex"]["detail"]["hit"])
        self.assertEqual(d["skill"], "Web Research")
        self.assertEqual(d["stages"]["router"]["detail"]["tools"], 14)
        self.assertEqual(st["guard"], "error")                    # declined
        self.assertFalse(d["stages"]["guard"]["detail"]["approved"])
        self.assertEqual(d["llm_steps"], 3)
        self.assertEqual(d["waits"], [12.0])
        self.assertIn("first_token_ms", d["stages"]["llm"]["detail"])
        lanes = [(s["lane"], s["label"]) for s in d["spans"]]
        self.assertIn(("tools", "research"), lanes)
        self.assertIn(("llm", "rate limit 12s"), lanes)
        self.assertTrue(any(l == "guard" for l, _ in lanes))
        self.assertTrue(all(s["end"] is not None for s in d["spans"]))  # nothing left open after end()

    def test_rate_limit_wait_is_not_counted_as_model_slowness(self):
        self.typed("compare two things")
        self.tr.observe("brain", {"label": "cloud:x", "where": "cloud"})
        self.tr.observe("thinking", {"step": 1})
        self.tr.observe("ratelimit", {"seconds": 20})   # before any token: the request was queued
        self.tr.observe("token", {"text": "<say>"})
        ft = self.out.sent[-1]["stages"]["llm"]["detail"]["first_token_ms"]
        self.assertLess(ft, 1000)                         # not 20 s

    def test_false_wake_during_a_live_turn_does_not_take_over(self):
        live = self.typed("tell me a long story")
        w = self.tr.detached("wake")
        self.tr.mark("trigger", "done", turn=w, score=0.42)
        self.tr.mark("verify", "error", turn=w, how="transcript", heard="Thank you.")
        self.tr.end("false wake", turn=w)
        self.assertIs(self.tr.current, live)
        self.assertFalse(live.done)
        # a real wake (barge-in) does take over, and closes the old turn as interrupted
        w2 = self.tr.detached("wake")
        self.tr.adopt(w2)
        self.assertIs(self.tr.current, w2)
        self.assertEqual(live.outcome, "interrupted")
        self.assertTrue(live.done)

    def test_voice_turn_latency_includes_end_of_turn_and_stt(self):
        t = self.tr.begin("button")
        now = time.time()
        self.tr.set_mark("quiet", now - 1.2, t)
        self.tr.set_mark("rec_end", now, t)
        self.tr.set_mark("stt_end", now + 0.5, t)
        self.tr.set_mark("say_ready", now + 1.5, t)
        self.tr.set_mark("audio", now + 2.0, t)
        self.tr.set_mark("heard", now + 2.1, t)
        seg = {s["name"]: s["ms"] for s in t.to_dict()["latency"]["segments"]}
        self.assertEqual(seg, {"end_of_turn": 1200, "stt": 500, "think": 1000, "tts": 500, "playback": 100})
        self.assertEqual(t.to_dict()["latency"]["total"], 3300)

    def test_finished_turns_survive_a_restart(self):
        self.typed("hello")
        self.tr.observe("final", {"text": "Hi."})
        self.tr.end("answered")
        again = Tracer(Collect(), self.tmp / "trace.jsonl")
        snap = again.snapshot()
        self.assertEqual(len(snap), 1)
        self.assertEqual(snap[0]["text"], "hello")
        self.assertEqual(again.begin("typed").id, snap[0]["id"] + 1)

    def test_late_playback_report_is_saved(self):
        self.typed("hi")
        self.tr.observe("final", {"text": "Hello."})
        self.tr.observe("audio", {"mp3": "x"})
        self.tr.end("answered")                   # the turn closes when the audio is *sent*…
        time.sleep(0.01)
        self.tr.heard()                           # …the window reports playback a moment later
        snap = Tracer(Collect(), self.tmp / "trace.jsonl").snapshot()
        self.assertEqual(len(snap), 1)            # one turn, not two
        self.assertEqual(snap[0]["latency"]["via"], "heard")

    def test_silent_reply_is_flagged(self):
        # found by the smoke test: synthesis hung twice, no audio was sent, yet the stage showed "done"
        self.typed("what is 2^10")
        self.tr.observe("brain", {"label": "reflex · calculate · 0.97", "where": "reflex", "confidence": 0.97})
        self.tr.observe("final", {"text": '<say mood="neutral">It\'s 1,024.</say>\n2^10 = 1,024'})
        self.tr.mark("tts", "live", at="tts_start")
        self.tr.set_mark("say_ready", time.time() + 0.01)
        self.tr.end("answered")
        d = self.out.sent[-1]
        self.assertEqual(d["stages"]["tts"]["status"], "error")
        self.assertTrue(any("silent" in e for e in d["errors"]))
        lat = d["latency"]
        self.assertEqual(lat["via"], "shown")
        self.assertLessEqual(sum(s["ms"] for s in lat["segments"]), lat["total"] + 1)

    def test_stop_ends_the_turn(self):
        self.typed("count to a million")
        self.tr.observe("thinking", {"step": 1})
        self.tr.observe("stopped", {"quiet": False})
        d = self.out.sent[-1]
        self.assertTrue(d["done"])
        self.assertEqual(d["outcome"], "stopped")
        self.assertNotIn("live", {v["status"] for v in d["stages"].values()})


if __name__ == "__main__":
    unittest.main()
