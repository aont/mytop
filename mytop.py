#!/usr/bin/env python3
import argparse
import curses
import os
import pwd
import signal
import time
from dataclasses import dataclass
from typing import Dict, Optional, Tuple, List


CLK_TCK = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")


@dataclass
class ProcSample:
    pid: int
    user: str
    uid: int
    cpu_ticks: int          # utime + stime
    starttime: int          # /proc/<pid>/stat field 22
    rss_bytes: int
    command: str


@dataclass
class ProcRow:
    pid: int
    user: str
    pcpu: float
    pmem: float
    dtime_ticks: int
    total_ticks: int
    command: str


def read_mem_total_bytes() -> int:
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                # kB
                return int(line.split()[1]) * 1024
    return 1


def uid_to_user(uid: int, cache: Dict[int, str]) -> str:
    if uid in cache:
        return cache[uid]
    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        name = str(uid)
    cache[uid] = name
    return name


def read_uid(pid: int) -> Optional[int]:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Uid:"):
                    return int(line.split()[1])  # effective uid
    except OSError:
        return None
    return None


def read_command(pid: int, fallback_comm: str) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            data = f.read()
        if data:
            parts = data.rstrip(b"\0").split(b"\0")
            cmd = " ".join(p.decode("utf-8", errors="replace") for p in parts)
            return cmd
    except OSError:
        pass
    return fallback_comm


def parse_proc_stat(pid: int) -> Optional[Tuple[str, int, int, int]]:
    """
    Return:
      comm, cpu_ticks, starttime, rss_pages

    /proc/<pid>/stat fields:
      14 utime
      15 stime
      22 starttime
      24 rss
    """
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as f:
            s = f.read()
    except OSError:
        return None

    # comm is inside parentheses and may contain spaces or ')'.
    rparen = s.rfind(")")
    if rparen == -1:
        return None

    lparen = s.find("(")
    if lparen == -1:
        return None

    comm = s[lparen + 1:rparen]
    rest = s[rparen + 2:].split()

    # rest[0] is field 3: state
    try:
        utime = int(rest[11])       # field 14
        stime = int(rest[12])       # field 15
        starttime = int(rest[19])   # field 22
        rss_pages = int(rest[21])   # field 24
    except (IndexError, ValueError):
        return None

    return comm, utime + stime, starttime, rss_pages


def list_pids() -> List[int]:
    pids = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            pids.append(int(name))
    return pids


def read_processes(user_cache: Dict[int, str]) -> Dict[int, ProcSample]:
    samples: Dict[int, ProcSample] = {}

    for pid in list_pids():
        parsed = parse_proc_stat(pid)
        if parsed is None:
            continue

        comm, cpu_ticks, starttime, rss_pages = parsed

        uid = read_uid(pid)
        if uid is None:
            continue

        user = uid_to_user(uid, user_cache)
        command = read_command(pid, comm)

        samples[pid] = ProcSample(
            pid=pid,
            user=user,
            uid=uid,
            cpu_ticks=cpu_ticks,
            starttime=starttime,
            rss_bytes=max(0, rss_pages) * PAGE_SIZE,
            command=command,
        )

    return samples


def format_time_plus(ticks: int) -> str:
    """
    top の TIME+ 風。
    CPU ticks -> H:MM:SS.hh
    """
    total_seconds = ticks / CLK_TCK
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = int(total_seconds % 60)
    hundredths = int((total_seconds - int(total_seconds)) * 100)

    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}.{hundredths:02d}"
    return f"{minutes:02d}:{seconds:02d}.{hundredths:02d}"


def truncate(s: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(s) <= width:
        return s
    if width == 1:
        return "…"
    return s[:width - 1] + "…"


def build_rows(
    current: Dict[int, ProcSample],
    previous: Dict[int, ProcSample],
    baselines: Dict[int, Tuple[int, int]],
    interval: float,
    mem_total: int,
) -> List[ProcRow]:
    rows: List[ProcRow] = []

    for pid, cur in current.items():
        # PID reuse detection.
        # Same PID but different starttime means別プロセスなので基準を張り直す。
        baseline = baselines.get(pid)
        if baseline is None or baseline[0] != cur.starttime:
            baselines[pid] = (cur.starttime, cur.cpu_ticks)
            base_ticks = cur.cpu_ticks
        else:
            base_ticks = baseline[1]

        dtime_ticks = max(0, cur.cpu_ticks - base_ticks)

        prev = previous.get(pid)
        if prev is not None and prev.starttime == cur.starttime and interval > 0:
            delta_ticks = max(0, cur.cpu_ticks - prev.cpu_ticks)
            pcpu = (delta_ticks / CLK_TCK) / interval * 100.0
        else:
            pcpu = 0.0

        pmem = cur.rss_bytes / mem_total * 100.0 if mem_total > 0 else 0.0

        rows.append(
            ProcRow(
                pid=pid,
                user=cur.user,
                pcpu=pcpu,
                pmem=pmem,
                dtime_ticks=dtime_ticks,
                total_ticks=cur.cpu_ticks,
                command=cur.command,
            )
        )

    # 終了したPIDのbaselineを掃除
    live_pids = set(current.keys())
    for pid in list(baselines.keys()):
        if pid not in live_pids:
            baselines.pop(pid, None)

    return rows


def draw(
    stdscr,
    rows: List[ProcRow],
    refresh_sec: float,
    sort_key: str,
    start_mono: float,
):
    stdscr.erase()
    height, width = stdscr.getmaxyx()

    elapsed = time.monotonic() - start_mono
    now = time.strftime("%H:%M:%S")

    title = (
        f"dtop - {now}  "
        f"uptime-of-tool: {elapsed:,.1f}s  "
        f"delay: {refresh_sec:g}s  "
        f"sort: {sort_key}  "
        f"q: quit"
    )
    stdscr.addnstr(0, 0, title, width - 1, curses.A_BOLD)

    header = f"{'PID':>7} {'USER':<10} {'%CPU':>6} {'%MEM':>6} {'DTIME+':>12} {'TIME+':>12} COMMAND"
    stdscr.addnstr(1, 0, truncate(header, width - 1), width - 1, curses.A_REVERSE)
    stdscr.chgat(1, 0, width, curses.A_REVERSE)

    max_rows = max(0, height - 2)

    fixed_width = 7 + 1 + 10 + 1 + 6 + 1 + 6 + 1 + 12 + 1 + 12 + 1
    cmd_width = max(0, width - fixed_width - 1)

    for i, r in enumerate(rows[:max_rows], start=2):
        line = (
            f"{r.pid:7d} "
            f"{truncate(r.user, 10):<10} "
            f"{r.pcpu:6.1f} "
            f"{r.pmem:6.1f} "
            f"{format_time_plus(r.dtime_ticks):>12} "
            f"{format_time_plus(r.total_ticks):>12} "
            f"{truncate(r.command, cmd_width)}"
        )
        try:
            # 本文行は背景色・文字色を指定せず、端末のデフォルト色で描画する。
            stdscr.addnstr(i, 0, line, width - 1, curses.A_NORMAL)
        except curses.error:
            pass

    stdscr.refresh()


def sort_rows(rows: List[ProcRow], key: str) -> List[ProcRow]:
    if key == "pid":
        return sorted(rows, key=lambda r: r.pid)
    if key == "cpu":
        return sorted(rows, key=lambda r: r.pcpu, reverse=True)
    if key == "mem":
        return sorted(rows, key=lambda r: r.pmem, reverse=True)
    if key == "time":
        return sorted(rows, key=lambda r: r.total_ticks, reverse=True)

    # default: 起動後からの積算CPU時間
    return sorted(rows, key=lambda r: r.dtime_ticks, reverse=True)


def curses_main(stdscr, args):
    curses.curs_set(0)

    # 端末側のデフォルト背景色・文字色を使う。
    # カラムヘッダーなどの属性指定はそのまま維持する。
    if curses.has_colors():
        curses.start_color()
        try:
            curses.use_default_colors()
        except curses.error:
            pass
    stdscr.bkgd(" ", curses.A_NORMAL)

    stdscr.nodelay(True)
    stdscr.timeout(100)

    user_cache: Dict[int, str] = {}
    mem_total = read_mem_total_bytes()

    baselines: Dict[int, Tuple[int, int]] = {}
    previous: Dict[int, ProcSample] = {}

    sort_key = args.sort
    start_mono = time.monotonic()
    last_sample_mono = start_mono

    # 初回サンプル: ここを DTIME+ の基準にする
    current = read_processes(user_cache)
    for pid, p in current.items():
        baselines[pid] = (p.starttime, p.cpu_ticks)
    previous = current

    next_sample = time.monotonic()

    while True:
        ch = stdscr.getch()
        if ch in (ord("q"), ord("Q")):
            break
        elif ch in (ord("d"), ord("D")):
            sort_key = "dtime"
        elif ch in (ord("p"), ord("P")):
            sort_key = "cpu"
        elif ch in (ord("m"), ord("M")):
            sort_key = "mem"
        elif ch in (ord("t"), ord("T")):
            sort_key = "time"
        elif ch in (ord("n"), ord("N")):
            sort_key = "pid"

        now = time.monotonic()
        if now >= next_sample:
            current = read_processes(user_cache)
            interval = max(0.001, now - last_sample_mono)

            rows = build_rows(
                current=current,
                previous=previous,
                baselines=baselines,
                interval=interval,
                mem_total=mem_total,
            )
            rows = sort_rows(rows, sort_key)

            draw(
                stdscr=stdscr,
                rows=rows,
                refresh_sec=args.delay,
                sort_key=sort_key,
                start_mono=start_mono,
            )

            previous = current
            last_sample_mono = now
            next_sample = now + args.delay

        time.sleep(0.02)


def parse_args():
    parser = argparse.ArgumentParser(
        description="top-like process viewer with DTIME+ since this tool started"
    )
    parser.add_argument(
        "-d",
        "--delay",
        type=float,
        default=1.0,
        help="refresh interval seconds, default: 1.0",
    )
    parser.add_argument(
        "-s",
        "--sort",
        choices=["dtime", "cpu", "mem", "time", "pid"],
        default="dtime",
        help="initial sort key, default: dtime",
    )
    return parser.parse_args()


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    args = parse_args()
    curses.wrapper(curses_main, args)


if __name__ == "__main__":
    main()
