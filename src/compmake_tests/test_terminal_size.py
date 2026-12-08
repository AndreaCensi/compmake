import fcntl
import os
import pty
import struct
import termios
from unittest import TestCase
from unittest.mock import patch

from compmake_utils import terminal_size
from compmake_utils.terminal_size import getTerminalSize
from compmake_utils.terminal_size import ioctl_GWINSZ


class TerminalSizeTest(TestCase):
    def test_ioctl_gwinsz_pty(self) -> None:
        try:
            master_fd, slave_fd = pty.openpty()
        except OSError as e:
            self.skipTest(f"pty.openpty() unavailable: {e}")

        try:
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 42, 132, 0, 0))
            self.assertEqual(ioctl_GWINSZ(slave_fd), (42, 132))
        finally:
            os.close(slave_fd)
            os.close(master_fd)

    def test_ioctl_gwinsz_non_tty(self) -> None:
        read_fd, write_fd = os.pipe()
        try:
            self.assertIsNone(ioctl_GWINSZ(read_fd))
            self.assertIsNone(ioctl_GWINSZ(write_fd))
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_get_terminal_size_fallback_when_ctermid_succeeds_and_ioctl_none(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")}
        with (
            patch.dict(os.environ, clean_env, clear=True),
            patch.object(terminal_size, "ioctl_GWINSZ", return_value=None) as mock_ioctl,
            patch.object(terminal_size.os, "ctermid", return_value="/dev/tty"),
            patch.object(terminal_size.os, "open", return_value=999) as mock_open,
            patch.object(terminal_size.os, "close") as mock_close,
        ):
            result = getTerminalSize()
        self.assertEqual(result, (80, 25))
        mock_open.assert_called_once_with("/dev/tty", os.O_RDONLY)
        mock_close.assert_called_once_with(999)
        self.assertEqual(mock_ioctl.call_count, 4)

    def test_get_terminal_size_fallback_real_devnull_ctermid(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")}
        real_ioctl = ioctl_GWINSZ

        def ioctl_none_on_stdio(fd: int):
            if fd in (0, 1, 2):
                return None
            return real_ioctl(fd)

        with (
            patch.dict(os.environ, clean_env, clear=True),
            patch.object(terminal_size, "ioctl_GWINSZ", side_effect=ioctl_none_on_stdio),
            patch.object(terminal_size.os, "ctermid", return_value=os.devnull),
        ):
            result = getTerminalSize()
        self.assertEqual(result, (80, 25))

    def test_get_terminal_size_closes_ctermid_fd_on_ioctl_error(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")}

        def ioctl_side_effect(fd: int):
            if fd == 999:
                raise RuntimeError("boom")
            return None

        with (
            patch.dict(os.environ, clean_env, clear=True),
            patch.object(terminal_size, "ioctl_GWINSZ", side_effect=ioctl_side_effect),
            patch.object(terminal_size.os, "ctermid", return_value="/dev/tty"),
            patch.object(terminal_size.os, "open", return_value=999),
            patch.object(terminal_size.os, "close") as mock_close,
        ):
            result = getTerminalSize()
        self.assertEqual(result, (80, 25))
        mock_close.assert_called_once_with(999)

    def test_get_terminal_size_fallback_when_ctermid_open_fails(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in ("COLUMNS", "LINES")}
        with (
            patch.dict(os.environ, clean_env, clear=True),
            patch.object(terminal_size, "ioctl_GWINSZ", return_value=None),
            patch.object(terminal_size.os, "open", side_effect=OSError("no controlling terminal")),
        ):
            result = getTerminalSize()
        self.assertEqual(result, (80, 25))

    def test_get_terminal_size_env_override(self) -> None:
        with (
            patch.dict(os.environ, {"COLUMNS": "144", "LINES": "55"}),
            patch.object(terminal_size, "ioctl_GWINSZ", return_value=None),
            patch.object(terminal_size.os, "open", side_effect=OSError("no controlling terminal")),
        ):
            result = getTerminalSize()
        self.assertEqual(result, (144, 55))
