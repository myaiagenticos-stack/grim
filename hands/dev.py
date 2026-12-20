"""Grim developer hands 🛠️💻 Toolchains, git, builds, containers.

One entry point: action(action, target="", text="") -> str.

Contract (same spirit as hands/system_api.py):
- READ_ONLY actions never mutate; CONFIRM_ACTIONS (git_commit,
  build_run, test_run) must be confirmed by Grim's single
  permission gate first -- needs_confirm(action).
- Absent tool/daemon is graceful: read-only -> "SKIP: ... not
  available ...", mutating -> "ERROR: ... not available ...".
  Never a fake success.
- Every command is an argv list, no shell, and NO arbitrary command
  text: build/test only accept the fixed allowlist
  make / cargo / npm / pytest, mapped to fixed argv.
- Paths (git repo, project, compose, build/test dir) must resolve
  INSIDE the user's home directory. Relative paths resolve against
  home. ".." escapes and symlinks pointing outside home are
  rejected before anything runs.
- Outputs are short human summaries, capped at 1200 chars.
- git_commit refuses a clean tree, stages all changes, commits with
  the given message as one argv element, and verifies by reading
  the new HEAD back.
- _runner(cmd, timeout) -> (rc, out, err) is module-level and
  patchable for tests; default is subprocess, list-only, timeout.
"""
import os
import re
import subprocess
from collections import Counter

ACTIONS = (
    "dev_versions", "python_info", "node_info", "rust_info",
    "go_info", "java_info", "gcc_info",
    "git_status", "git_log", "git_diff_stat", "git_branch",
    "git_commit", "build_run", "test_run",
    "docker_list", "podman_list", "virsh_list", "compose_list",
    "ide_list", "project_info",
)

READ_ONLY = frozenset({
    "dev_versions", "python_info", "node_info", "rust_info",
    "go_info", "java_info", "gcc_info",
    "git_status", "git_log", "git_diff_stat", "git_branch",
    "docker_list", "podman_list", "virsh_list", "compose_list",
    "ide_list", "project_info",
})

# Caller must confirm (Grim gate) before running these.
CONFIRM_ACTIONS = frozenset({"git_commit", "build_run", "test_run"})

BUILD_TOOLS = ("make", "cargo", "npm", "pytest")

_MAX_LEN = 1200
_MAX_ITEMS = 20


def needs_confirm(action) -> bool:
    """True if the caller must get user confirmation first."""
    return str(action or "").strip().lower() in CONFIRM_ACTIONS


# --- injectable runner -------------------------------------------------
def _default_runner(cmd, timeout):
    env = {**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")}
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True,
                           timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{cmd[0]}: timed out after {timeout}s"
    except OSError as e:
        return 126, "", f"{cmd[0]}: {e}"
    return r.returncode, r.stdout or "", r.stderr or ""


_runner = _default_runner  # patchable in tests


def _run(cmd, timeout=15):
    rc, out, err = _runner(list(cmd), timeout)
    return int(rc), out or "", err or ""


# --- helpers -----------------------------------------------------------
def _cap(s, limit=_MAX_LEN):
    s = (s or "").strip()
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


_ABSENT = re.compile(
    r"command not found|no such file or directory|"
    r"cannot connect to the docker daemon|is the docker daemon "
    r"running|failed to connect|connection refused|"
    r"cannot connect to libvirt|no such interface|not supported|"
    r"unable to connect|dial unix|permission denied.*docker",
    re.I)


def _is_absent(rc, out, err):
    return rc == 127 or bool(_ABSENT.search(f"{out}\n{err}"))


def _fail(label, rc, out, err, read_only):
    detail = _cap((err or out or "").strip().splitlines()[0]
                  if (err or out or "").strip() else f"exit {rc}", 300)
    if _is_absent(rc, out, err):
        if read_only:
            return f"SKIP: {label} not available on this system ({detail})"
        return f"ERROR: {label} not available on this system ({detail})"
    return f"ERROR: {label} failed (exit {rc}): {detail}"


def _items(lines, total=None):
    lines = list(lines)
    total = len(lines) if total is None else total
    body = "\n".join(lines[:_MAX_ITEMS])
    if total > _MAX_ITEMS:
        body += f"\n… and {total - _MAX_ITEMS} more"
    return body


def _home():
    return os.path.realpath(os.path.expanduser("~"))


def _home_dir(target, kind="directory"):
    """Resolve target inside home -> absolute path, or None.

    Empty target means home itself. Relative paths resolve against
    home (not cwd). realpath collapses '..' and symlinks, so an
    escape or an outward symlink resolves outside home -> None.
    """
    t = str(target or "").strip()
    if any(ord(c) < 32 for c in t):
        return None
    home = _home()
    if not t or t == "~":
        return home
    expanded = os.path.expanduser(t)
    if not os.path.isabs(expanded):
        expanded = os.path.join(home, expanded)
    resolved = os.path.realpath(expanded)
    if resolved == home or resolved.startswith(home + os.sep):
        return resolved
    return None


def _bad_path(target):
    return _cap(f"ERROR: invalid path target {str(target)[:80]!r} "
                "(must be a directory inside your home; rejected, "
                "nothing run)")


def _require_dir(target):
    """(path, None) or (None, error_string)."""
    path = _home_dir(target)
    if path is None:
        return None, _bad_path(target)
    if not os.path.isdir(path):
        return None, _cap(f"ERROR: directory does not exist: {path} "
                          "(nothing run)")
    return path, None


def _tail(text, lines=8):
    rows = [l.rstrip() for l in (text or "").splitlines() if l.strip()]
    return "\n".join(rows[-lines:])


# --- toolchain versions --------------------------------------------------
def _version_of(cmd, timeout=20):
    """First version-ish line, or None if the tool is absent/fails."""
    rc, out, err = _run(cmd, timeout=timeout)
    if rc != 0:
        return None
    for line in f"{out}\n{err}".splitlines():
        if line.strip():
            return line.strip()[:120]
    return None


def _dev_versions():
    probes = [("Python", ["python3", "--version"]),
              ("Node", ["node", "--version"]),
              ("Rust", ["rustc", "--version"]),
              ("Go", ["go", "version"]),
              ("Java", ["java", "-version"]),
              ("GCC", ["gcc", "--version"]),
              ("Git", ["git", "--version"])]
    lines, missing = [], []
    for label, cmd in probes:
        version = _version_of(cmd)
        if version:
            lines.append(f"{label}: {version}")
        else:
            missing.append(label)
    if not lines:
        return ("SKIP: developer tools not available on this system "
                "(none of python3/node/rustc/go/java/gcc/git "
                "answered)")
    suffix = (f"\nnot installed: {', '.join(missing)}"
              if missing else "")
    return _cap("🛠️ Developer tools:\n" + "\n".join(lines) + suffix)


def _toolchain_info(label, emoji, probes, required_cmd):
    """probes: [(name, cmd)]; first probe is the required tool."""
    rc, out, err = _run(required_cmd, timeout=20)
    if rc != 0:
        return _fail(label, rc, out, err, read_only=True)
    first = next((l.strip() for l in f"{out}\n{err}".splitlines()
                  if l.strip()), "")
    parts = [f"{probes[0][0]}: {first[:120]}"]
    for name, cmd in probes[1:]:
        version = _version_of(cmd)
        parts.append(f"{name}: {version if version else 'not installed'}")
    return _cap(f"{emoji} " + "; ".join(parts))


def _python_info():
    return _toolchain_info(
        "Python (python3)", "🐍",
        [("Python", ["python3", "--version"]),
         ("pip", ["python3", "-m", "pip", "--version"])],
        ["python3", "--version"])


def _node_info():
    return _toolchain_info(
        "Node (node)", "🟢",
        [("Node", ["node", "--version"]),
         ("npm", ["npm", "--version"])],
        ["node", "--version"])


def _rust_info():
    return _toolchain_info(
        "Rust (rustc)", "🦀",
        [("rustc", ["rustc", "--version"]),
         ("cargo", ["cargo", "--version"])],
        ["rustc", "--version"])


def _go_info():
    rc, out, err = _run(["go", "version"], timeout=20)
    if rc != 0:
        return _fail("Go (go)", rc, out, err, read_only=True)
    version = out.strip().splitlines()[0] if out.strip() else "go"
    parts = [version[:120]]
    rc2, gopath, _ = _run(["go", "env", "GOPATH"], timeout=20)
    if rc2 == 0 and gopath.strip():
        parts.append(f"GOPATH: {gopath.strip()}")
    return _cap("🐹 Go — " + "; ".join(parts))


def _java_info():
    return _toolchain_info(
        "Java (java)", "☕",
        [("java", ["java", "-version"]),
         ("javac", ["javac", "-version"])],
        ["java", "-version"])


def _gcc_info():
    return _toolchain_info(
        "GCC (gcc)", "⚙️",
        [("gcc", ["gcc", "--version"]),
         ("g++", ["g++", "--version"])],
        ["gcc", "--version"])


# --- git (repo must be inside home) --------------------------------------
def _git(repo, *args, timeout=60):
    return _run(["git", "-C", repo, *args], timeout=timeout)


def _git_fail(repo, rc, out, err, read_only=True):
    if re.search(r"not a git repository", f"{out}{err}", re.I):
        return f"ERROR: {repo} is not a git repository"
    return _fail(f"git in {repo}", rc, out, err, read_only=read_only)


def _git_status(target):
    repo, error = _require_dir(target)
    if error:
        return error
    rc, out, err = _git(repo, "status", "--porcelain=v1", "--branch")
    if rc != 0:
        return _git_fail(repo, rc, out, err)
    branch, changes = "?", []
    for line in out.splitlines():
        if line.startswith("## "):
            branch = line[3:].strip()
        elif line.strip():
            changes.append(line.rstrip()[:140])
    if not changes:
        return _cap(f"🌿 Git {repo}: branch {branch}, working tree "
                    "clean.")
    return _cap(f"🌿 Git {repo}: branch {branch}, "
                f"{len(changes)} changed file(s):\n"
                + _items(changes))


def _git_log(target, text):
    repo, error = _require_dir(target)
    if error:
        return error
    count = str(text or "").strip()
    if count:
        if not count.isdigit() or not 1 <= int(count) <= 50:
            return _cap(f"ERROR: invalid log count {count[:40]!r} "
                        "(1-50; rejected, nothing run)")
        n = count
    else:
        n = "10"
    rc, out, err = _git(repo, "log", "--oneline", "-n", n)
    if rc != 0:
        if re.search(r"does not have any commits|"
                     r"bad default revision|unknown revision",
                     f"{out}{err}", re.I):
            return f"🌿 Git {repo}: no commits yet."
        return _git_fail(repo, rc, out, err)
    lines = [l.strip()[:160] for l in out.splitlines() if l.strip()]
    if not lines:
        return f"🌿 Git {repo}: no commits yet."
    return _cap(f"🌿 Git log {repo} (latest {len(lines)}):\n"
                + _items(lines))


def _git_diff_stat(target):
    repo, error = _require_dir(target)
    if error:
        return error
    rc, out, err = _git(repo, "diff", "--stat", "HEAD")
    if rc != 0:
        if re.search(r"bad revision|unknown revision|"
                     r"ambiguous argument 'HEAD'", f"{out}{err}", re.I):
            return (f"🌿 Git {repo}: no HEAD commit yet, so no diff "
                    "against HEAD.")
        return _git_fail(repo, rc, out, err)
    lines = [l.rstrip()[:160] for l in out.splitlines() if l.strip()]
    if not lines:
        return f"🌿 Git {repo}: no changes against HEAD (clean)."
    return _cap(f"🌿 Git diff --stat {repo}:\n" + _items(lines))


def _git_branch(target):
    repo, error = _require_dir(target)
    if error:
        return error
    rc, out, err = _git(repo, "branch", "--list")
    if rc != 0:
        return _git_fail(repo, rc, out, err)
    branches, current = [], None
    for line in out.splitlines():
        name = line.strip().lstrip("* ").strip()
        if not name:
            continue
        if line.strip().startswith("*"):
            current = name
        branches.append(name)
    if not branches:
        return f"🌿 Git {repo}: no branches yet (no commits?)."
    return _cap(f"🌿 Git {repo}: current branch {current or '?'}, "
                f"{len(branches)} branch(es): "
                + ", ".join(branches[:_MAX_ITEMS])
                + (f" … and {len(branches) - _MAX_ITEMS} more"
                   if len(branches) > _MAX_ITEMS else ""))


def _git_commit(target, text):
    repo, error = _require_dir(target)
    if error:
        return error
    message = str(text or "").strip()
    if not message:
        return "ERROR: git_commit needs a commit message in text"
    if len(message) > 500 or any(ord(c) < 32 for c in message):
        return ("ERROR: invalid commit message (single line, "
                "max 500 chars; rejected, nothing run)")
    rc, out, err = _git(repo, "status", "--porcelain=v1")
    if rc != 0:
        return _git_fail(repo, rc, out, err, read_only=False)
    if not out.strip():
        return (f"ERROR: nothing to commit in {repo} — working tree "
                "is clean (refused, nothing run)")
    changed = len([l for l in out.splitlines() if l.strip()])
    rc, out, err = _git(repo, "add", "-A")
    if rc != 0:
        return _git_fail(repo, rc, out, err, read_only=False)
    rc, out, err = _git(repo, "commit", "-m", message, timeout=120)
    if rc != 0:
        detail = _cap(_tail(f"{out}\n{err}", 3), 400)
        return _cap(f"ERROR: git commit in {repo} failed "
                    f"(exit {rc}): {detail}")
    rc2, head, _ = _git(repo, "log", "-1", "--oneline")  # verify
    head = head.strip().splitlines()[0] if head.strip() else ""
    if rc2 != 0 or message not in head:
        return (f"🌿 Committed {changed} changed file(s) in {repo}, "
                "but HEAD read-back did not confirm the message — "
                "check git_log.")
    return _cap(f"🌿 Committed {changed} changed file(s) in {repo}: "
                f"{head[:160]} (verified).")


# --- build / test (fixed allowlist, no arbitrary command text) ----------
_BUILD_ARGV = {
    "make": lambda d: ["make", "-C", d],
    "cargo": lambda d: ["cargo", "build", "--manifest-path",
                        os.path.join(d, "Cargo.toml")],
    "npm": lambda d: ["npm", "--prefix", d, "run", "build"],
    # pytest has no build step: collect-only proves tests import.
    "pytest": lambda d: ["python3", "-m", "pytest",
                         "--collect-only", "-q", d],
}
_TEST_ARGV = {
    "make": lambda d: ["make", "-C", d, "test"],
    "cargo": lambda d: ["cargo", "test", "--manifest-path",
                        os.path.join(d, "Cargo.toml")],
    "npm": lambda d: ["npm", "--prefix", d, "test"],
    "pytest": lambda d: ["python3", "-m", "pytest", "-q", d],
}
_MARKERS = {
    "make": ("Makefile", "makefile", "GNUmakefile"),
    "cargo": ("Cargo.toml",),
    "npm": ("package.json",),
    "pytest": (),  # tests can live anywhere under the dir
}


def _build_or_test(kind, target, text):
    directory, error = _require_dir(target)
    if error:
        return error
    tool = str(text or "").strip().lower()
    if tool not in BUILD_TOOLS:
        return _cap(f"ERROR: invalid {kind} tool "
                    f"{str(text)[:60]!r} (allowlist only: "
                    + "/".join(BUILD_TOOLS)
                    + "; no arbitrary commands, nothing run)")
    markers = _MARKERS[tool]
    if markers and not any(os.path.isfile(os.path.join(directory, m))
                           for m in markers):
        return (f"ERROR: no {'/'.join(markers)} in {directory}, so "
                f"{tool} has nothing to {kind} (nothing run)")
    argv = (_BUILD_ARGV if kind == "build" else _TEST_ARGV)[tool](
        directory)
    rc, out, err = _run(argv, timeout=600)
    label = f"{tool} {kind} in {directory}"
    if rc != 0:
        if _is_absent(rc, out, err):
            return _fail(label, rc, out, err, read_only=False)
        detail = _cap(_tail(f"{out}\n{err}"), 700)
        return _cap(f"ERROR: {label} failed (exit {rc}):\n{detail}")
    note = (" (pytest collect-only: tests import/collect cleanly)"
            if kind == "build" and tool == "pytest" else "")
    detail = _cap(_tail(f"{out}\n{err}", 5), 500)
    return _cap(f"✅ {label} succeeded{note}."
                + (f"\n{detail}" if detail else ""))


# --- containers / VMs -----------------------------------------------------
def _container_list(tool, label, emoji):
    rc, out, err = _run(
        [tool, "ps", "-a", "--format",
         "{{.Names}}\t{{.Image}}\t{{.Status}}"], timeout=30)
    if rc != 0:
        return _fail(f"{label} ({tool} ps)", rc, out, err,
                     read_only=True)
    rows = []
    for line in out.splitlines():
        fields = line.split("\t")
        if len(fields) >= 3 and fields[0].strip():
            rows.append(f"{fields[0].strip()} — {fields[1].strip()}, "
                        f"{fields[2].strip()}")
        elif line.strip():
            rows.append(line.strip()[:140])
    if not rows:
        return f"{emoji} {label}: no containers."
    return _cap(f"{emoji} {label} containers ({len(rows)}):\n"
                + _items(rows))


def _virsh_list():
    rc, out, err = _run(["virsh", "list", "--all"], timeout=30)
    if rc != 0:
        return _fail("libvirt (virsh list)", rc, out, err,
                     read_only=True)
    rows = []
    for line in out.splitlines():
        m = re.match(r"\s*(?:\d+|-)\s+(\S+)\s+(.+?)\s*$", line)
        if m and m.group(1) != "Name":
            rows.append(f"{m.group(1)} — {m.group(2).strip()}")
    if not rows:
        return "🖥️ libvirt VMs: none defined."
    return _cap(f"🖥️ libvirt VMs ({len(rows)}):\n" + _items(rows))


_COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml",
                  "compose.yml", "compose.yaml")


def _compose_list(target):
    directory, error = _require_dir(target)
    if error:
        return error
    found = [f for f in _COMPOSE_FILES
             if os.path.isfile(os.path.join(directory, f))]
    if not found:
        return (f"🐳 Compose: no compose file "
                f"({'/'.join(_COMPOSE_FILES)}) in {directory}.")
    compose_file = os.path.join(directory, found[0])
    rc, out, err = _run(
        ["docker", "compose", "--project-directory", directory,
         "-f", compose_file, "ps", "--format",
         "{{.Name}}\t{{.Service}}\t{{.Status}}"], timeout=60)
    if rc != 0:
        result = _fail("docker compose ps", rc, out, err,
                       read_only=True)
        return _cap(result + f" (found {found[0]} in {directory})")
    rows = []
    for line in out.splitlines():
        fields = line.split("\t")
        if len(fields) >= 3 and fields[0].strip():
            rows.append(f"{fields[0].strip()} ({fields[1].strip()}) "
                        f"— {fields[2].strip()}")
        elif line.strip():
            rows.append(line.strip()[:140])
    if not rows:
        return (f"🐳 Compose {found[0]} in {directory}: no "
                "containers running/created.")
    return _cap(f"🐳 Compose {found[0]} services ({len(rows)}):\n"
                + _items(rows))


# --- IDEs / project info ---------------------------------------------------
_IDES = ("code", "codium", "idea", "pycharm", "webstorm", "clion",
         "goland", "rider", "android-studio", "zed", "subl", "atom",
         "gedit", "gnome-text-editor", "kate", "mousepad", "geany",
         "eclipse", "netbeans", "qtcreator", "kdevelop")


def _ide_list():
    rc, out, err = _run(["which", *_IDES], timeout=30)
    if rc == 127 or _is_absent(rc, out, err):
        return _fail("IDE detection (which)", rc, out, err,
                     read_only=True)
    found = []
    for line in out.splitlines():
        path = line.strip()
        if path.startswith("/"):
            found.append(os.path.basename(path))
    if not found:
        return ("🧑‍💻 IDEs/editors: none of the known ones found on "
                "PATH (" + ", ".join(_IDES[:6]) + ", …).")
    return _cap(f"🧑‍💻 IDEs/editors on PATH ({len(found)}): "
                + ", ".join(found))


_PROJECT_MARKERS = (
    (".git", "git repo"), ("package.json", "Node/npm"),
    ("Cargo.toml", "Rust/cargo"), ("pyproject.toml", "Python"),
    ("requirements.txt", "Python (requirements)"),
    ("go.mod", "Go"), ("pom.xml", "Java/Maven"),
    ("build.gradle", "Java/Gradle"), ("Makefile", "Make"),
    ("CMakeLists.txt", "CMake"), ("docker-compose.yml", "Compose"),
    ("compose.yml", "Compose"), ("Dockerfile", "Docker"),
    ("composer.json", "PHP"), ("Gemfile", "Ruby"),
    ("*.csproj", ".NET"),
)
_EXT_LANG = {".py": "Python", ".rs": "Rust", ".js": "JavaScript",
             ".ts": "TypeScript", ".go": "Go", ".java": "Java",
             ".c": "C", ".h": "C", ".cpp": "C++", ".cs": "C#",
             ".php": "PHP", ".rb": "Ruby", ".sh": "Shell",
             ".html": "HTML", ".css": "CSS", ".qml": "QML"}


def _project_info(target):
    directory, error = _require_dir(target)
    if error:
        return error
    try:
        names = sorted(os.listdir(directory))
    except OSError as e:
        return f"ERROR: cannot list {directory} ({e})"
    kinds = []
    for marker, label in _PROJECT_MARKERS:
        if marker.startswith("*."):
            hit = any(n.endswith(marker[1:]) for n in names)
        else:
            hit = marker in names
        if hit and label not in kinds:
            kinds.append(label)
    langs = Counter()
    dirs = files = 0
    for name in names:
        full = os.path.join(directory, name)
        if os.path.isdir(full):
            dirs += 1
        else:
            files += 1
            lang = _EXT_LANG.get(os.path.splitext(name)[1].lower())
            if lang:
                langs[lang] += 1
    parts = [f"📁 Project {directory}: {files} file(s), {dirs} "
             "folder(s) at top level"]
    if kinds:
        parts.append("type: " + ", ".join(kinds))
    if langs:
        parts.append("top languages: " + ", ".join(
            f"{lang}×{n}" for lang, n in langs.most_common(4)))
    visible = [n for n in names if not n.startswith(".")]
    if visible:
        parts.append("contains: " + ", ".join(visible[:12])
                     + (f" … and {len(visible) - 12} more"
                        if len(visible) > 12 else ""))
    return _cap("; ".join(parts) + ".")


# --- dispatch --------------------------------------------------------------
def action(action, target="", text="") -> str:
    a = str(action or "").strip().lower()
    t = str(target or "").strip()
    if a == "dev_versions":
        return _dev_versions()
    if a == "python_info":
        return _python_info()
    if a == "node_info":
        return _node_info()
    if a == "rust_info":
        return _rust_info()
    if a == "go_info":
        return _go_info()
    if a == "java_info":
        return _java_info()
    if a == "gcc_info":
        return _gcc_info()
    if a == "git_status":
        return _git_status(t)
    if a == "git_log":
        return _git_log(t, text)
    if a == "git_diff_stat":
        return _git_diff_stat(t)
    if a == "git_branch":
        return _git_branch(t)
    if a == "git_commit":
        return _git_commit(t, text)
    if a == "build_run":
        return _build_or_test("build", t, text)
    if a == "test_run":
        return _build_or_test("test", t, text)
    if a == "docker_list":
        return _container_list("docker", "Docker", "🐳")
    if a == "podman_list":
        return _container_list("podman", "Podman", "🦭")
    if a == "virsh_list":
        return _virsh_list()
    if a == "compose_list":
        return _compose_list(t)
    if a == "ide_list":
        return _ide_list()
    if a == "project_info":
        return _project_info(t)
    return _cap(f"ERROR: unknown dev action {a[:60]!r}. Use: "
                + "/".join(ACTIONS))
