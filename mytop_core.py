#!/usr/bin/env python3
import argparse
import curses
import os
import pwd
import signal
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Tuple


CLK_TCK = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
BASE_SORT_KEYS = ("dtime", "cpu", "mem", "time", "pid")
BASE_COLUMNS = ["pid", "user", "pcpu", "pmem", "dtime", "time", "command"]


@dataclass
class ProcSample:
    pid: int
    user: str
    uid: int
    cpu_ticks: int
    starttime: int
    rss_bytes: int
    command: str
    extra: Dict[str, int] = field(default_factory=dict)


@dataclass
class ProcRow:
    pid: int
    user: str
    pcpu: float
    pmem: float
    dtime_ticks: int
    total_ticks: int
    command: str
    extra: Dict[str, int] = field(default_factory=dict)

    def __getattr__(self, name: str) -> int:
        try:
            return self.extra[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


@dataclass(frozen=True)
class ColumnSpec:
    key: str
    title: str
    width: Optional[int]
    align: str
    formatter: Callable[[ProcRow], str]


ExtraCollector = Callable[[int], Dict[str, int]]
ExtraDeltaBuilder = Callable[[ProcSample, Mapping[str, int]], Dict[str, int]]


def read_mem_total_bytes() -> int:
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("MemTotal:"):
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
                    return int(line.split()[1])
    except OSError:
        return None
    return None


def read_command(pid: int, fallback_comm: str) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            data = f.read()
        if data:
            parts = data.rstrip(b"\0").split(b"\0")
            return " ".join(p.decode("utf-8", errors="replace") for p in parts)
    except OSError:
        pass
    return fallback_comm


def parse_proc_stat(pid: int) -> Optional[Tuple[str, int, int, int]]:
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as f:
            s = f.read()
    except OSError:
        return None

    rparen = s.rfind(")")
    lparen = s.find("(")
    if rparen == -1 or lparen == -1:
        return None

    comm = s[lparen + 1:rparen]
    rest = s[rparen + 2:].split()
    try:
        utime = int(rest[11])
        stime = int(rest[12])
        starttime = int(rest[19])
        rss_pages = int(rest[21])
    except (IndexError, ValueError):
        return None
    return comm, utime + stime, starttime, rss_pages


def list_pids() -> List[int]:
    return [int(name) for name in os.listdir("/proc") if name.isdigit()]


def read_processes(user_cache: Dict[int, str], extra_collector: Optional[ExtraCollector] = None) -> Dict[int, ProcSample]:
    samples: Dict[int, ProcSample] = {}
    for pid in list_pids():
        parsed = parse_proc_stat(pid)
        if parsed is None:
            continue
        comm, cpu_ticks, starttime, rss_pages = parsed
        uid = read_uid(pid)
        if uid is None:
            continue
        samples[pid] = ProcSample(
            pid=pid,
            user=uid_to_user(uid, user_cache),
            uid=uid,
            cpu_ticks=cpu_ticks,
            starttime=starttime,
            rss_bytes=max(0, rss_pages) * PAGE_SIZE,
            command=read_command(pid, comm),
            extra=extra_collector(pid) if extra_collector else {},
        )
    return samples


def format_time_plus(ticks: int) -> str:
    total_seconds = ticks / CLK_TCK
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    seconds = int(total_seconds % 60)
    hundredths = int((total_seconds - int(total_seconds)) * 100)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}.{hundredths:02d}"
    return f"{minutes:02d}:{seconds:02d}.{hundredths:02d}"


def format_count(n: int) -> str:
    sign = "-" if n < 0 else ""
    n = abs(n)
    for base, suffix in ((1_000_000_000_000, "T"), (1_000_000_000, "G"), (1_000_000, "M"), (1_000, "K")):
        if n >= base:
            value = n / base
            if value >= 100:
                return f"{sign}{value:.0f}{suffix}"
            if value >= 10:
                return f"{sign}{value:.1f}{suffix}"
            return f"{sign}{value:.2f}{suffix}"
    return f"{sign}{n}"


def truncate(s: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(s) <= width:
        return s
    if width == 1:
        return "…"
    return s[:width - 1] + "…"


def format_cell(value: str, width: int, align: str) -> str:
    value = truncate(value, width)
    if align == "left":
        return f"{value:<{width}}"
    return f"{value:>{width}}"


def basic_column_specs() -> Dict[str, ColumnSpec]:
    return {
        "pid": ColumnSpec("pid", "PID", 7, "right", lambda r: str(r.pid)),
        "user": ColumnSpec("user", "USER", 10, "left", lambda r: r.user),
        "pcpu": ColumnSpec("pcpu", "%CPU", 6, "right", lambda r: f"{r.pcpu:.1f}"),
        "pmem": ColumnSpec("pmem", "%MEM", 6, "right", lambda r: f"{r.pmem:.1f}"),
        "dtime": ColumnSpec("dtime", "DTIME+", 12, "right", lambda r: format_time_plus(r.dtime_ticks)),
        "time": ColumnSpec("time", "TIME+", 12, "right", lambda r: format_time_plus(r.total_ticks)),
        "command": ColumnSpec("command", "COMMAND", None, "left", lambda r: r.command),
    }


def build_rows(current: Dict[int, ProcSample], previous: Dict[int, ProcSample], baselines: Dict[int, Tuple[int, int, Dict[str, int]]], interval: float, mem_total: int, extra_delta_builder: Optional[ExtraDeltaBuilder] = None) -> List[ProcRow]:
    rows: List[ProcRow] = []
    for pid, cur in current.items():
        baseline = baselines.get(pid)
        if baseline is None or baseline[0] != cur.starttime:
            baselines[pid] = (cur.starttime, cur.cpu_ticks, dict(cur.extra))
            base_ticks = cur.cpu_ticks
            base_extra = cur.extra
        else:
            base_ticks = baseline[1]
            base_extra = baseline[2]
        prev = previous.get(pid)
        pcpu = 0.0
        if prev is not None and prev.starttime == cur.starttime and interval > 0:
            pcpu = (max(0, cur.cpu_ticks - prev.cpu_ticks) / CLK_TCK) / interval * 100.0
        extra = extra_delta_builder(cur, base_extra) if extra_delta_builder else {}
        rows.append(ProcRow(pid, cur.user, pcpu, cur.rss_bytes / mem_total * 100.0 if mem_total > 0 else 0.0, max(0, cur.cpu_ticks - base_ticks), cur.cpu_ticks, cur.command, extra))
    live_pids = set(current.keys())
    for pid in list(baselines.keys()):
        if pid not in live_pids:
            baselines.pop(pid, None)
    return rows


def draw(stdscr, rows: List[ProcRow], refresh_sec: float, sort_key: str, start_mono: float, columns: List[str], specs: Dict[str, ColumnSpec], title_name: str, manual_refresh: bool, sort_hint: str) -> None:
    stdscr.erase()
    height, width = stdscr.getmaxyx()
    elapsed = time.monotonic() - start_mono
    now = time.strftime("%H:%M:%S")
    refresh_label = "refresh: manual" if manual_refresh else f"delay: {refresh_sec:g}s"
    refresh_hint = "Space/Enter:update " if manual_refresh else ""
    title = f"{title_name} - {now}  uptime-of-tool: {elapsed:,.1f}s  {refresh_label}  sort: {sort_key}  q:quit {refresh_hint}{sort_hint}"
    screen_width = max(0, width - 1)
    stdscr.addnstr(0, 0, title, screen_width, curses.A_BOLD)
    selected_specs = [specs[c] for c in columns]
    separators_width = max(0, len(selected_specs) - 1)
    fixed_width = sum(spec.width or 0 for spec in selected_specs)
    variable_count = sum(1 for spec in selected_specs if spec.width is None)
    variable_width = max(0, screen_width - fixed_width - separators_width) // variable_count if variable_count else 0

    def effective_width(spec: ColumnSpec) -> int:
        return spec.width if spec.width is not None else variable_width

    header = " ".join(format_cell(spec.title, effective_width(spec), spec.align) for spec in selected_specs)
    stdscr.addnstr(1, 0, truncate(header, screen_width), screen_width, curses.A_REVERSE)
    for i, row in enumerate(rows[:max(0, height - 2)], start=2):
        line = " ".join(format_cell(spec.formatter(row), effective_width(spec), spec.align) for spec in selected_specs)
        try:
            stdscr.addnstr(i, 0, truncate(line, screen_width), screen_width)
        except curses.error:
            pass
    stdscr.refresh()


def sort_rows(rows: List[ProcRow], key: str, extra_sort_keys: Tuple[str, ...] = ()) -> List[ProcRow]:
    if key == "pid":
        return sorted(rows, key=lambda r: r.pid)
    if key == "cpu":
        return sorted(rows, key=lambda r: r.pcpu, reverse=True)
    if key == "mem":
        return sorted(rows, key=lambda r: r.pmem, reverse=True)
    if key == "time":
        return sorted(rows, key=lambda r: r.total_ticks, reverse=True)
    if key in extra_sort_keys:
        return sorted(rows, key=lambda r: getattr(r, key), reverse=True)
    return sorted(rows, key=lambda r: r.dtime_ticks, reverse=True)


def parse_columns(value: str, specs: Dict[str, ColumnSpec]) -> List[str]:
    columns = [c.strip() for c in value.split(",") if c.strip()]
    if not columns:
        raise argparse.ArgumentTypeError("--columns must contain at least one column")
    unknown = [c for c in columns if c not in specs]
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown column(s): {', '.join(unknown)}. Valid columns: {', '.join(specs.keys())}")
    return columns


def key_to_sort_key(ch: int, current_sort_key: str, extra_keymap: Mapping[int, str]) -> Tuple[str, bool]:
    if ch in (ord("q"), ord("Q")):
        return current_sort_key, True
    mapping = {ord("d"): "dtime", ord("D"): "dtime", ord("p"): "cpu", ord("P"): "cpu", ord("m"): "mem", ord("M"): "mem", ord("t"): "time", ord("T"): "time", ord("n"): "pid", ord("N"): "pid", **extra_keymap}
    return mapping.get(ch, current_sort_key), False


def curses_main(stdscr, args, *, specs: Dict[str, ColumnSpec], default_columns: List[str], title_name: str = "dtop", extra_collector: Optional[ExtraCollector] = None, extra_delta_builder: Optional[ExtraDeltaBuilder] = None, extra_sort_keys: Tuple[str, ...] = (), extra_keymap: Optional[Mapping[int, str]] = None, sort_hint: str = "d:DTIME p:CPU m:MEM t:TIME n:PID") -> None:
    curses.curs_set(0)
    if curses.has_colors():
        curses.start_color()
        try:
            curses.use_default_colors()
        except curses.error:
            pass
    try:
        stdscr.bkgd(" ", curses.color_pair(0))
    except curses.error:
        pass
    manual_refresh = getattr(args, "manual_refresh", False)
    stdscr.nodelay(not manual_refresh)
    stdscr.timeout(-1 if manual_refresh else 100)
    user_cache: Dict[int, str] = {}
    mem_total = read_mem_total_bytes()
    baselines: Dict[int, Tuple[int, int, Dict[str, int]]] = {}
    previous: Dict[int, ProcSample] = {}
    sort_key = args.sort
    columns = getattr(args, "columns", default_columns)
    start_mono = time.monotonic()
    last_sample_mono = start_mono

    def sample_and_draw(last_previous: Dict[int, ProcSample], last_mono: float) -> Tuple[Dict[int, ProcSample], float, List[ProcRow]]:
        now = time.monotonic()
        current = read_processes(user_cache, extra_collector)
        rows = build_rows(current, last_previous, baselines, max(0.001, now - last_mono), mem_total, extra_delta_builder)
        rows = sort_rows(rows, sort_key, extra_sort_keys)
        draw(stdscr, rows, args.delay, sort_key, start_mono, columns, specs, title_name, manual_refresh, sort_hint)
        return current, now, rows

    previous, last_sample_mono, rows = sample_and_draw(previous, last_sample_mono)
    next_sample = time.monotonic() + args.delay
    extra_keymap = extra_keymap or {}
    while True:
        ch = stdscr.getch()
        if ch != -1:
            if ch == curses.KEY_RESIZE:
                draw(stdscr, rows, args.delay, sort_key, start_mono, columns, specs, title_name, manual_refresh, sort_hint)
                continue
            sort_key, should_quit = key_to_sort_key(ch, sort_key, extra_keymap)
            if should_quit:
                break
            previous, last_sample_mono, rows = sample_and_draw(previous, last_sample_mono)
            next_sample = last_sample_mono + args.delay
            if manual_refresh:
                continue
        if not manual_refresh and time.monotonic() >= next_sample:
            previous, last_sample_mono, rows = sample_and_draw(previous, last_sample_mono)
            next_sample = last_sample_mono + args.delay
        time.sleep(0.02)


def add_common_args(parser: argparse.ArgumentParser, sort_choices: List[str]) -> None:
    parser.add_argument("-d", "--delay", type=float, default=1.0, help="refresh interval seconds, default: 1.0")
    parser.add_argument("-s", "--sort", choices=sort_choices, default="dtime", help="initial sort key, default: dtime")


def add_column_args(parser: argparse.ArgumentParser, specs: Dict[str, ColumnSpec], default_columns: List[str]) -> None:
    parser.add_argument("--columns", type=lambda s: parse_columns(s, specs), default=default_columns, help="comma-separated columns to display. Use --list-columns to show available columns.")
    parser.add_argument("--list-columns", action="store_true", help="list available column keys and exit")


def handle_list_columns(args, specs: Dict[str, ColumnSpec]) -> None:
    if getattr(args, "list_columns", False):
        for key, spec in specs.items():
            print(f"{key:<24} {spec.title}")
        raise SystemExit(0)


def run(main_func: Callable, args) -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    curses.wrapper(main_func, args)
