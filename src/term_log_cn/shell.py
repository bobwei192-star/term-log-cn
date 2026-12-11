"""PTY 包装 shell 与 stdin 管道模式。"""

from __future__ import annotations

import os
import pty
import select
import signal
import struct
import sys
import termios
import tty

from .output import OutputManager
from .parser import PROMPT_MARKER, CONT_MARKER, OutputParser
from .translator import LogTranslator
from .width import strip_ansi, terminal_size


def set_window_size(fd: int) -> None:
    try:
        cols, rows = terminal_size()
        packed = struct.pack("HHHH", rows, cols, 0, 0)
        import fcntl

        fcntl.ioctl(fd, termios.TIOCSWINSZ, packed)
    except Exception:
        pass


def run_wrapped_shell(shell: str, translator: LogTranslator, out: OutputManager) -> int:
    env = os.environ.copy()
    env["PS1"] = "\x01\x1b]1337;TERMLOGCN-PROMPT\x07\x02\\u@\\h:\\w\\$ "
    env["PS2"] = "\x01\x1b]1337;TERMLOGCN-CONT\x07\x02> "
    env["TERMLOGCN"] = "1"

    pid, master_fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe(shell, [shell, "-i"], env)
        except Exception as exc:  # noqa: BLE001
            os.write(2, f"无法启动 {shell}: {exc}\n".encode("utf-8"))
            os._exit(127)

    set_window_size(master_fd)

    old_attrs = None
    stdin_fd = sys.stdin.fileno()
    if os.isatty(stdin_fd):
        old_attrs = termios.tcgetattr(stdin_fd)
        tty.setraw(stdin_fd)

    def on_winch(signum, frame):
        set_window_size(master_fd)

    previous_winch = signal.signal(signal.SIGWINCH, on_winch)

    parser = OutputParser(
        out,
        lambda text, info: translator.translate(text, info),
    )

    selector = select.select
    status = 0
    try:
        while True:
            try:
                readable, _, _ = selector([stdin_fd, master_fd], [], [], 0.2)
            except (OSError, ValueError):
                break
            for fd in readable:
                if fd == stdin_fd:
                    try:
                        data = os.read(stdin_fd, 65536)
                    except OSError:
                        data = b""
                    if not data:
                        continue
                    try:
                        os.write(master_fd, data)
                    except OSError:
                        pass
                elif fd == master_fd:
                    try:
                        data = os.read(master_fd, 65536)
                    except OSError:
                        data = b""
                    if not data:
                        break
                    parser.feed(data)
            try:
                waited, result = os.waitpid(pid, os.WNOHANG)
                if waited == pid:
                    if os.WIFEXITED(result):
                        status = os.WEXITSTATUS(result)
                    elif os.WIFSIGNALED(result):
                        status = 128 + os.WTERMSIG(result)
                    while True:
                        try:
                            rest = os.read(master_fd, 65536)
                        except OSError:
                            break
                        if not rest:
                            break
                        parser.feed(rest)
                    break
            except ChildProcessError:
                break
    except KeyboardInterrupt:
        try:
            os.write(master_fd, b"\x03")
        except OSError:
            pass
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        status = 130
    finally:
        signal.signal(signal.SIGWINCH, previous_winch)
        if old_attrs is not None:
            try:
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_attrs)
            except Exception:
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass

    return status


def run_stdin_mode(translator: LogTranslator, out: OutputManager) -> int:
    for raw in sys.stdin.buffer:
        out.write_raw(raw)
        plain = strip_ansi(raw)
        if not plain:
            continue
        info = out.make_line_info(plain)
        translator.translate(plain, info)
    return 0
