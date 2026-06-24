#!/usr/bin/env python3
import argparse

from mytop_core import BASE_COLUMNS, BASE_SORT_KEYS, add_common_args, basic_column_specs, curses_main, run


def parse_args():
    parser = argparse.ArgumentParser(
        description="top-like process viewer with DTIME+ since this tool started"
    )
    add_common_args(parser, list(BASE_SORT_KEYS))
    return parser.parse_args()


def main():
    args = parse_args()
    specs = basic_column_specs()
    run(
        lambda stdscr, parsed_args: curses_main(
            stdscr,
            parsed_args,
            specs=specs,
            default_columns=BASE_COLUMNS,
            title_name="mytop",
        ),
        args,
    )


if __name__ == "__main__":
    main()
