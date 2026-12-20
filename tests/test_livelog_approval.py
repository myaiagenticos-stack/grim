"""Live-log approval-loop regressions 💀

Parallel package installs (brave-origin + htop) queued two pendings;
Mirza said yes repeatedly and Grim re-asked forever because voice
yes was refused with >1 pending. Now: FIFO queue, voice yes/no
binds the OLDEST pending exact hash (one per utterance), Urdu/
Devanagari yes/no, approval_token binding, CONFIRM_LOOP anti-loop,
and input_control sequence/typing = normal gui_action semantics.
Run: PYTHONPATH=. python -m unittest tests.test_livelog_approval -v
"""
import asyncio
import json
import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_TMP = tempfile.mkdtemp(prefix="grim-livelog-test-")
os.environ.setdefault("HOME", _TMP)
os.environ.setdefault("AGENT_MEMORY_DB", os.path.join(_TMP, "mem.db"))


def _mod(name, **attrs):
    if name in sys.modules and name == "agent":
        return sys.modules[name]
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules.setdefault(name, m)
    return sys.modules[name]


class _Tool:
    def __init__(self, fn):
        self._func = fn


class _Agent:
    def __init__(self, instructions=None):
        self.instructions = instructions


if "agent" not in sys.modules:
    _mod("dotenv", load_dotenv=lambda *a, **k: None)
    _t = _mod("google.genai.types", ThinkingConfig=lambda **k: None)
    _mod("google.genai", types=_t)
    _mod("google", genai=sys.modules["google.genai"])
    _agents = _mod("livekit.agents", Agent=_Agent, AgentSession=object,
                   RoomInputOptions=object, function_tool=_Tool,
                   JobContext=object,
                   cli=types.SimpleNamespace(run_app=lambda *a, **k: None),
                   WorkerOptions=lambda **k: None)
    _plugins = _mod("livekit.plugins", google=types.SimpleNamespace(),
                    noise_cancellation=types.SimpleNamespace())
    _mod("livekit", agents=_agents, plugins=_plugins)
    _mod("hands.vault", status=lambda: {}, setup=lambda *a: {},
         unlock=lambda *a: True, lock=lambda: None, list=lambda: [],
         put=lambda *a: {}, put_bytes=lambda *a: {}, get=lambda *a: "",
         delete=lambda *a: None, unlock_fingerprint=lambda: False)

import agent  # noqa: E402
from core import harness  # noqa: E402
from core.permissions import Permissions  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        harness.reset_anti_loop()
        harness.perms.cancel_approval()
        harness.perms.set_mode("once")
        agent._vault_expect_until = 0.0
        agent._agent_speaking = False
        agent._answers_pos = None
        agent._answers_ino = None
        agent.ANSWERS_PATH = os.path.join(self.tmp.name, "answers.jsonl")
        agent.SESSION_FLAG_PATH = os.path.join(self.tmp.name, "session.json")
        agent._GRIM_DIR = self.tmp.name

    def tearDown(self):
        harness.reset_anti_loop()
        harness.perms.cancel_approval()
        harness.perms.set_mode("once")
        agent._vault_expect_until = 0.0


class FifoQueueTest(Base):
    def test_two_pendings_yes_approves_oldest_only(self):
        p = Permissions()
        p.request_approval("install brave-origin",
                           description="shell_task: install brave-origin")
        p.request_approval("install htop",
                           description="shell_task: install htop")
        q = p.pending_queue()
        self.assertEqual([e["label"] for e in q],
                         ["shell_task: install brave-origin",
                          "shell_task: install htop"])
        self.assertEqual([e["position"] for e in q], [1, 2])
        self.assertTrue(all(e["expires_in"] > 0 for e in q))
        self.assertTrue(p.approve_pending_from_transcript("yes"))
        self.assertTrue(p.consume_approval("install brave-origin"))
        self.assertFalse(p.consume_approval("install htop"))
        self.assertEqual(p.pending_count(), 1)
        # second yes approves the second
        self.assertTrue(p.approve_pending_from_transcript("yes"))
        self.assertTrue(p.consume_approval("install htop"))
        self.assertEqual(p.pending_count(), 0)

    def test_no_cancels_oldest_only(self):
        p = Permissions()
        p.request_approval("a", description="A")
        p.request_approval("b", description="B")
        self.assertFalse(p.approve_pending_from_transcript("no"))
        self.assertEqual([e["label"] for e in p.pending_queue()], ["B"])

    def test_urdu_and_devanagari_yes_no(self):
        for word in ("haan", "han", "ji haan", "theek hai", "kar do",
                     "हाँ", "हां", "confirm", "allow", "do it"):
            p = Permissions()
            p.request_approval("x")
            self.assertTrue(p.approve_pending_from_transcript(word), word)
            self.assertTrue(p.consume_approval("x"), word)
        for word in ("nahi", "नहीं"):
            p = Permissions()
            p.request_approval("x")
            self.assertFalse(p.approve_pending_from_transcript(word), word)
            self.assertEqual(p.pending_count(), 0, word)

    def test_generic_ok_is_not_approval(self):
        p = Permissions()
        p.request_approval("x")
        for word in ("ok", "okay", "hmm", "yes but wait"):
            self.assertFalse(p.approve_pending_from_transcript(word), word)
        self.assertEqual(p.pending_count(), 1)

    def test_rerequest_keeps_order_and_counts_asks(self):
        p = Permissions()
        p.request_approval("a", description="A")
        p.request_approval("b", description="B")
        entry = p.request_approval("a", description="A")
        self.assertEqual(entry["ask_count"], 2)
        self.assertEqual(entry["position"], 1)  # did not jump queue
        self.assertEqual([e["label"] for e in p.pending_queue()],
                         ["A", "B"])

    def test_expiry_clears_metadata_and_blocks_approve(self):
        p = Permissions()
        p.request_approval("a", description="A")
        h = p.oldest_pending_hash()
        p._pending[h] = 0  # expired
        self.assertEqual(p.pending_queue(), [])
        self.assertEqual(p._labels, {})
        self.assertEqual(p._ask_counts, {})
        self.assertFalse(p.approve_hash(h))
        self.assertFalse(p.approve_pending_from_transcript("yes"))

    def test_island_approve_hash_exact_unchanged(self):
        p = Permissions()
        p.request_approval("a", description="A")
        p.request_approval("b", description="B")
        self.assertTrue(p.approve_hash(p._hash("b")))  # tap on B
        self.assertTrue(p.consume_approval("b"))
        self.assertEqual([e["label"] for e in p.pending_queue()], ["A"])


class AgentTranscriptTest(Base):
    def _arm(self, name):
        key = agent._akey("shell", name)
        agent._request_approval(key, f"install {name}")
        return key

    def test_yes_binds_oldest_even_with_multiple_pending(self):
        k1 = self._arm("brave-origin")
        k2 = self._arm("htop")
        out = agent._handle_user_transcript("yes")
        self.assertEqual(out, "approved")
        self.assertEqual(agent._pending_count(), 1)
        self.assertTrue(harness.perms.consume_approval(k1))
        self.assertFalse(harness.perms.consume_approval(k2))
        out = agent._handle_user_transcript("haan")
        self.assertEqual(out, "approved")
        self.assertTrue(harness.perms.consume_approval(k2))

    def test_no_cancels_oldest_outcome_denied(self):
        self._arm("brave-origin")
        k2 = self._arm("htop")
        out = agent._handle_user_transcript("nahi")
        self.assertEqual(out, "denied")
        self.assertEqual(agent._pending_count(), 1)
        self.assertEqual(harness.perms.pending_queue()[0]["label"],
                         "install htop")
        self.assertFalse(harness.perms.consume_approval(k2))

    def test_elevation_by_voice_grants_full_then_session(self):
        # Hard rule: Mirza grants FULL/SESSION by voice; the grant
        # covers pending normal actions (no re-ask loop).
        ran = []
        harness.register_tool(
            "livelog_elevate", lambda **kw: ran.append(kw) or "ran",
            "gated", permission_action="gui_action")
        out = harness.execute_tool("livelog_elevate", pkg="htop")
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(agent._pending_count(), 1)
        out = agent._handle_user_transcript("full access")
        self.assertEqual(out, "mode-full")
        self.assertTrue(harness.perms.full_access)
        # Grant auto-executes the pending normal action, no re-ask.
        key = harness._approval_key("livelog_elevate",
                                    {"pkg": "htop"})
        self.assertEqual(harness.wait_approved(key, timeout=5),
                         "ran")
        self.assertEqual(len(ran), 1)
        self.assertEqual(agent._pending_count(), 0)
        out = agent._handle_user_transcript("session allow")
        self.assertEqual(out, "mode-session")
        self.assertTrue(harness.perms.session_allow)
        self.assertFalse(harness.perms.full_access)


class HarnessGateTokenTest(Base):
    def _register(self, name, ran):
        harness.register_tool(
            name, lambda **kw: ran.append(kw) or f"ran:{name}",
            "gated test tool", permission_action="gui_action")

    def test_parallel_shell_installs_queue_and_yes_flow(self):
        with mock.patch.object(
                harness, "_install_package",
                lambda pkg, runner=None: f"installed {pkg}"):
            out1 = harness.run_shell_task_sync("install brave-origin")
            out2 = harness.run_shell_task_sync("install htop")
            self.assertTrue(out1.startswith("CONFIRM_REQUIRED"), out1)
            self.assertIn("install brave-origin", out1)
            self.assertIn("queue position 1 of 1", out1)
            self.assertRegex(out1, r"approval_token=[0-9a-f]{12}")
            self.assertIn("install htop", out2)
            self.assertIn("queue position 2 of 2", out2)
            self.assertIn("confirm this exact action", out2)
            self.assertIn("AUTO-RETRIES this exact action", out2)
            # one yes -> oldest (brave-origin) runs, htop still waits
            self.assertTrue(
                harness.perms.approve_pending_from_transcript("yes"))
            self.assertEqual(
                harness.run_shell_task_sync("install brave-origin"),
                "installed brave-origin")
            out = harness.run_shell_task_sync("install htop")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            self.assertTrue(
                harness.perms.approve_pending_from_transcript("haan"))
            self.assertEqual(harness.run_shell_task_sync("install htop"),
                             "installed htop")

    def test_token_execute_after_yes_and_token_alone_grants_nothing(self):
        ran = []
        self._register("livelog_gated", ran)
        out = harness.execute_tool("livelog_gated", text="x")
        token = re.search(r"approval_token=([0-9a-f]{12})", out).group(1)
        # model re-calling with the token BEFORE Mirza's yes: no bypass
        out = harness.execute_tool("livelog_gated", text="x",
                                   approval_token=token)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(ran, [])
        self.assertTrue(
            harness.perms.approve_pending_from_transcript("yes"))
        out = harness.execute_tool("livelog_gated", text="x",
                                   approval_token=token)
        self.assertEqual(out, "ran:livelog_gated")
        self.assertEqual(ran, [{"text": "x"}])  # token never forwarded

    def test_wrong_token_never_bypasses_or_steals_approval(self):
        ran = []
        self._register("livelog_a", ran)
        self._register("livelog_b", ran)
        out_a = harness.execute_tool("livelog_a")
        token_a = re.search(r"approval_token=([0-9a-f]{12})",
                            out_a).group(1)
        harness.execute_tool("livelog_b")
        # forged token, no yes yet
        out = harness.execute_tool("livelog_a",
                                   approval_token="0" * 12)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(ran, [])
        # yes approves A (oldest); B with A's token must not run
        self.assertTrue(
            harness.perms.approve_pending_from_transcript("yes"))
        out = harness.execute_tool("livelog_b", approval_token=token_a)
        self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
        self.assertEqual(ran, [])
        # A's approval intact, consumable via its token
        out = harness.execute_tool("livelog_a", approval_token=token_a)
        self.assertEqual(out, "ran:livelog_a")

    def test_ask_count_three_is_confirm_loop_but_yes_still_works(self):
        ran = []
        self._register("livelog_loop", ran)
        out = ""
        for _ in range(3):
            out = harness.execute_tool("livelog_loop")
        self.assertTrue(out.startswith("CONFIRM_LOOP"), out)
        self.assertIn("still pending", out)
        self.assertIn("queue position 1 of 1", out)
        self.assertIn("say yes once per queued action", out)
        self.assertIn("tap Once on the island", out)
        self.assertRegex(out, r"approval_token=[0-9a-f]{12}")
        self.assertEqual(ran, [])
        self.assertTrue(
            harness.perms.approve_pending_from_transcript("theek hai"))
        self.assertEqual(harness.execute_tool("livelog_loop"),
                         "ran:livelog_loop")


class InputSequenceTest(Base):
    def _fake_input_hands(self, ran):
        mod = types.SimpleNamespace(
            READ_ONLY=frozenset({"backend_status"}),
            CONFIRM_ACTIONS=frozenset(
                {"sequence", "key_down", "mouse_down", "key_hold"}),
            needs_confirm=lambda a, t="", x="": a in (
                "sequence", "key_down", "mouse_down", "key_hold"),
            action=lambda a, t, x: ran.append((a, t, x)) or f"did {a}")
        return mock.patch.object(agent, "input_hands", mod)

    def _layer(self, action, target="", text=""):
        fake_self = object.__new__(agent.Assistant)
        return asyncio.run(fake_self._layer_action(
            "input_hands", action, target, text))

    SEQ = json.dumps([{"do": "type", "text": "hello"},
                      {"do": "key", "combo": "Enter"}])

    def test_sequence_session_and_full_do_not_confirm(self):
        ran = []
        with self._fake_input_hands(ran):
            harness.perms.set_mode("session")
            self.assertEqual(self._layer("sequence", text=self.SEQ),
                             "did sequence")
            harness.perms.set_mode("full")
            self.assertEqual(self._layer("sequence", text=self.SEQ),
                             "did sequence")
            self.assertEqual(self._layer("type_text", text="salam"),
                             "did type_text")
        self.assertEqual(len(ran), 3)

    def test_sequence_once_asks_and_voice_yes_works(self):
        ran = []
        with self._fake_input_hands(ran):
            out = self._layer("sequence", text=self.SEQ)
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            self.assertEqual(ran, [])
            self.assertEqual(agent._handle_user_transcript("haan"),
                             "approved")
            self.assertEqual(self._layer("sequence", text=self.SEQ),
                             "did sequence")

    def test_only_shutdown_restart_pay_combos_always_confirm(self):
        # FULL never asks except shutdown/restart/pay: Alt+F4 and
        # Super+L proceed; typed shutdown / Ctrl+Alt+Del confirm.
        ran = []
        with self._fake_input_hands(ran):
            harness.perms.set_mode("full")
            seq = json.dumps([{"do": "key", "combo": "Alt+F4"}])
            self.assertEqual(self._layer("sequence", text=seq),
                             "did sequence")
            self.assertEqual(self._layer("key_combo", text="Super+L"),
                             "did key_combo")
            self.assertEqual(len(ran), 2)
            out = self._layer("type_text", text="shutdown now")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            harness.perms.cancel_approval()
            out = self._layer("key_combo", text="ctrl+alt+Delete")
            self.assertTrue(out.startswith("CONFIRM_REQUIRED"), out)
            harness.perms.cancel_approval()
            self.assertEqual(len(ran), 2)  # neither ran unapproved
        self.assertIsNone(agent._input_always_confirm(
            "sequence", text=self.SEQ))
        self.assertIsNone(agent._input_always_confirm(
            "key_combo", text="Ctrl+S"))
        self.assertIsNone(agent._input_always_confirm(
            "key_combo", text="Super+L"))
        self.assertEqual(agent._input_always_confirm(
            "type_text", text="shutdown now"), "system_shutdown")


if __name__ == "__main__":
    unittest.main()
