__all__ = [
    "getTerminalSize",
    "get_screen_columns",
]

import os


# @memoized_reset
def get_screen_columns():
    ts = getTerminalSize()
    max_x, _ = ts

    fallback = 90
    if max_x <= 10 or max_x > 1024:
        #         msg = 'Very weird max screen size: %d' % max_x
        #         msg += '\n I will use %s.' % fallback
        #         sys.stderr.write(msg+'\n')

        return fallback
    #         raise ValueError(msg)

    return max_x


def getTerminalSize():
    """
    columns, lines = getTerminalSize()
    """
    cr = ioctl_GWINSZ(0) or ioctl_GWINSZ(1) or ioctl_GWINSZ(2)
    if not cr:
        try:
            fd = os.open(os.ctermid(), os.O_RDONLY)
            try:
                cr = ioctl_GWINSZ(fd)
            finally:
                # noinspection PyTypeChecker
                os.close(fd)
        except Exception:
            cr = None
    if not cr:
        cr = (25, 80)

    columns = int(cr[1])
    lines = int(cr[0])

    env = os.environ
    if "COLUMNS" in env:
        columns = int(env["COLUMNS"])
    if "LINES" in env:
        lines = int(env["LINES"])

    return columns, lines


def ioctl_GWINSZ(fd):
    try:
        import fcntl
        import struct
        import termios

        # struct winsize is 4 unsigned shorts (8 bytes: ws_row, ws_col, ws_xpixel, ws_ypixel);
        # Python 3.14+ raises SystemError if the input buffer is shorter than 8 bytes.
        # noinspection PyTypeChecker
        s = fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\x00" * 8)
        return struct.unpack("HHHH", s)[:2]
    except Exception:
        return None
