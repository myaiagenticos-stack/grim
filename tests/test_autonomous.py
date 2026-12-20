import os, tempfile, unittest
os.environ.setdefault("HOME", tempfile.mkdtemp())
from core.permissions import Permissions
from core.autonomous import critical_reason, command_block_reason, run_free_shell
class T(unittest.TestCase):
    def setUp(self):
        self.home=tempfile.mkdtemp(); os.environ["HOME"]=self.home
        import core.permissions as cp; cp.STATE=os.path.join(self.home,".config/grim/permissions.json")
        self.p=Permissions(); self.p.set_mode("full")
    def test_voice_cannot_enable(self):
        self.assertIn("ERROR",self.p.set_mode("autonomous"))
        self.assertIsNone(self.p.mode_from_transcript("autonomous on karo"))
        self.assertEqual(self.p.mode(),"full")
    def test_manual_enable_and_gate(self):
        self.p.set_mode("autonomous",manual_island=True)
        self.assertEqual(self.p.mode(),"autonomous")
        self.assertFalse(self.p.needs_confirm("package_install"))
        self.assertTrue(self.p.needs_confirm("shutdown"))
        self.assertTrue(self.p.needs_confirm("pay"))
    def test_restart_returns_full(self):
        self.p.set_mode("autonomous",manual_island=True); self.p.session_start()
        self.assertEqual(self.p.mode(),"full")
    def test_kill_switch_voice(self):
        self.p.set_mode("autonomous",manual_island=True)
        self.assertIn("KILL SWITCH",self.p.mode_from_transcript("beast off"))
        self.assertEqual(self.p.mode(),"full")
    def test_critical_paths(self):
        for x in ("/boot/vmlinuz","/etc/shadow","/usr/lib/x","/etc/fstab"):
            self.assertTrue(critical_reason(x),x)
        self.assertEqual(critical_reason("/etc/myapp.conf"),"")
        self.assertTrue(command_block_reason("rm -rf /etc"))
        self.assertTrue(command_block_reason("mkfs.ext4 /dev/sda1"))
        self.assertEqual(command_block_reason("echo hi | grep h"),"")
    def test_free_shell_mock_and_block(self):
        out=run_free_shell("echo hi",runner=lambda a,t:(0,"hi",""))
        self.assertIn("exit 0",out)
        self.assertIn("BLOCKED",run_free_shell("rm -rf /usr"))
    def test_helper_hardened_no_dead_privileged_verbs(self):
        # Audit 2026-12-20: service-*/system-write had no caller and
        # contradicted the threat model -- must stay removed. Only
        # validated config-write (one sysctl drop-in) may write root.
        h=open("scripts/grim-helper").read()
        self.assertNotIn('action == "system-write"',h)
        self.assertNotIn('"service-restart","service-status"',h)
        self.assertIn("config-write",h)
        self.assertIn("/etc/sysctl.d/99-grim.conf",h)
    def test_tiny_kill_button(self):
        q=open("frontend/qml/Main.qml").read()
        self.assertIn('visible: grim.permissionMode === "autonomous"',q)
        self.assertIn("grim.killSwitch()",q)
if __name__=="__main__": unittest.main()
