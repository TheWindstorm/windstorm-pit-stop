"""The shell Claude Code runs a hook command with, found the way the tests find it (one place, read by the
tests that run the real hook line and by the run's header line, so the log names it)."""
import os

def posix_sh():
    """The shell Claude Code runs a hook command with: sh on Linux and macOS. On Windows, Git for Windows' bash
    (Claude Code's own choice there; CLAUDE_CODE_GIT_BASH_PATH names it when set). Never WSL's bash.exe in System32,
    which is another system. None when there is none."""
    import shutil
    if os.name != "nt":
        return shutil.which("sh")
    for p in (os.environ.get("CLAUDE_CODE_GIT_BASH_PATH"), r"C:\Program Files\Git\bin\bash.exe", shutil.which("bash")):
        if p and os.path.isfile(p) and "system32" not in p.lower():
            return p
    return None
