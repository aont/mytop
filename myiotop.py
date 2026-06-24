#!/usr/bin/env python3
import argparse
from typing import Dict, Mapping

from mytop_core import (
    BASE_SORT_KEYS,
    ColumnSpec,
    ProcSample,
    add_column_args,
    add_common_args,
    basic_column_specs,
    curses_main,
    format_count,
    handle_list_columns,
    run,
)

IO_FIELDS = (
    "rchar",
    "wchar",
    "syscr",
    "syscw",
    "read_bytes",
    "write_bytes",
    "cancelled_write_bytes",
)

IO_SORT_KEYS = (
    "rchar",
    "wchar",
    "rwchar",
    "syscr",
    "syscw",
    "syscrw",
    "read_bytes",
    "write_bytes",
    "rw_bytes",
    "cancelled_write_bytes",
)

DEFAULT_COLUMNS = [
    "pid",
    "user",
    "pcpu",
    "pmem",
    "dtime",
    "time",
    "read_bytes",
    "write_bytes",
    "rw_bytes",
    "rchar",
    "wchar",
    "rwchar",
    "syscr",
    "syscw",
    "syscrw",
    "cancelled_write_bytes",
    "command",
]


def read_proc_io(pid: int) -> Dict[str, int]:
    values = {k: 0 for k in IO_FIELDS}
    try:
        with open(f"/proc/{pid}/io", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                key = key.strip()
                if key not in values:
                    continue
                try:
                    values[key] = int(value.strip())
                except ValueError:
                    values[key] = 0
    except OSError:
        pass
    return values


def delta_io(cur: ProcSample, base_io: Mapping[str, int]) -> Dict[str, int]:
    delta = {key: max(0, cur.extra.get(key, 0) - base_io.get(key, 0)) for key in IO_FIELDS}
    delta["syscrw"] = delta["syscr"] + delta["syscw"]
    delta["rwchar"] = delta["rchar"] + delta["wchar"]
    delta["rw_bytes"] = delta["read_bytes"] + delta["write_bytes"]
    return delta


def get_column_specs() -> Dict[str, ColumnSpec]:
    specs = basic_column_specs()
    command_spec = specs.pop("command")
    specs.update(
        {
            "rchar": ColumnSpec("rchar", "RCHAR", 9, "right", lambda r: format_count(r.rchar)),
            "wchar": ColumnSpec("wchar", "WCHAR", 9, "right", lambda r: format_count(r.wchar)),
            "rwchar": ColumnSpec("rwchar", "RWCHAR", 9, "right", lambda r: format_count(r.rwchar)),
            "syscr": ColumnSpec("syscr", "SYSCR", 9, "right", lambda r: format_count(r.syscr)),
            "syscw": ColumnSpec("syscw", "SYSCW", 9, "right", lambda r: format_count(r.syscw)),
            "syscrw": ColumnSpec("syscrw", "SYSCRW", 9, "right", lambda r: format_count(r.syscrw)),
            "read_bytes": ColumnSpec("read_bytes", "RBYTES", 9, "right", lambda r: format_count(r.read_bytes)),
            "write_bytes": ColumnSpec("write_bytes", "WBYTES", 9, "right", lambda r: format_count(r.write_bytes)),
            "rw_bytes": ColumnSpec("rw_bytes", "RWBYTES", 9, "right", lambda r: format_count(r.rw_bytes)),
            "cancelled_write_bytes": ColumnSpec("cancelled_write_bytes", "CANCEL", 9, "right", lambda r: format_count(r.cancelled_write_bytes)),
        }
    )
    specs["command"] = command_spec
    return specs


def parse_args():
    specs = get_column_specs()
    parser = argparse.ArgumentParser(
        description=(
            "top-like process viewer with DTIME+ and /proc/<pid>/io deltas "
            "since this tool started; optional manual refresh mode"
        )
    )
    add_common_args(parser, [*BASE_SORT_KEYS, *IO_SORT_KEYS])
    parser.add_argument(
        "--manual-refresh",
        action="store_true",
        help=(
            "disable periodic updates and refresh only when a key is pressed. "
            "Space/Enter refresh without changing the current sort key."
        ),
    )
    add_column_args(parser, specs, DEFAULT_COLUMNS)
    args = parser.parse_args()
    handle_list_columns(args, specs)
    return args


def main():
    args = parse_args()
    specs = get_column_specs()
    run(
        lambda stdscr, parsed_args: curses_main(
            stdscr,
            parsed_args,
            specs=specs,
            default_columns=DEFAULT_COLUMNS,
            title_name="myiotop",
            extra_collector=read_proc_io,
            extra_delta_builder=delta_io,
            extra_sort_keys=IO_SORT_KEYS,
            extra_keymap={
                ord("R"): "rw_bytes",
                ord("B"): "read_bytes",
                ord("W"): "write_bytes",
                ord("C"): "cancelled_write_bytes",
                ord("S"): "syscrw",
                ord("H"): "rwchar",
                ord("r"): "rchar",
                ord("w"): "wchar",
                ord("s"): "syscr",
                ord("c"): "syscw",
            },
            sort_hint="d:DTIME p:CPU m:MEM t:TIME n:PID R:RWBYTES B:RBYTES W:WBYTES C:CANCEL S:SYSCRW H:RWCHAR",
        ),
        args,
    )


if __name__ == "__main__":
    main()
