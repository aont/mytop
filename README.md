# mytop

`mytop` is a small collection of Linux terminal process viewers written in Python. The tools read process information from `/proc` and render an interactive `curses` interface similar to `top`.

## Tools

### `mytop.py`

A CPU- and memory-oriented process viewer that adds a `DTIME+` column. `DTIME+` shows cumulative CPU time consumed since the tool started, making it easy to see which processes used CPU during the current monitoring session.

### `myiotop.py`

An extended viewer that includes the same CPU and memory columns plus per-process `/proc/<pid>/io` deltas since startup. It can display read/write bytes, character counters, syscall counters, and cancelled write bytes.

## Requirements

- Linux with a mounted `/proc` filesystem
- Python 3.8 or newer
- A terminal supported by Python's `curses` module

No third-party Python packages are required.

## Installation

Install the project from the repository root:

```bash
python3 -m pip install .
```

For editable development installs, use:

```bash
python3 -m pip install -e .
```

## Usage

After installation, run either console command:

```bash
mytop
myiotop
```

You can also run the Python files directly from the repository checkout:

```bash
python3 mytop.py
python3 myiotop.py
```

If the scripts are executable, you can also run them as:

```bash
./mytop.py
./myiotop.py
```

## Common options

Both tools support:

```bash
-d, --delay SECONDS   Refresh interval in seconds (default: 1.0)
-s, --sort KEY        Initial sort key
```

`mytop.py` sort keys:

- `dtime` - cumulative CPU time since the tool started
- `cpu` - current CPU percentage
- `mem` - current memory percentage
- `time` - total process CPU time
- `pid` - process ID

Example:

```bash
python3 mytop.py --delay 2 --sort cpu
```

## `myiotop.py` options

`myiotop.py` adds I/O-related sort keys and display controls:

```bash
--manual-refresh      Refresh only when a key is pressed
--columns COLUMNS     Comma-separated column list
--list-columns        Print available columns and exit
```

Example using manual refresh and a shorter column list:

```bash
python3 myiotop.py --manual-refresh --columns pid,user,pcpu,read_bytes,write_bytes,command
```

List available columns:

```bash
python3 myiotop.py --list-columns
```

## Keyboard shortcuts

While either viewer is running:

- `q` / `Q` - quit
- `d` / `D` - sort by `DTIME+`
- `p` / `P` - sort by `%CPU`
- `m` / `M` - sort by `%MEM`
- `t` / `T` - sort by total `TIME+`
- `n` / `N` - sort by PID

Additional `myiotop.py` shortcuts:

- `R` - sort by read + write bytes
- `B` - sort by read bytes
- `W` - sort by write bytes
- `C` - sort by cancelled write bytes
- `S` - sort by read + write syscall count
- `H` - sort by read + write character count
- `r` - sort by `rchar`
- `w` - sort by `wchar`
- `s` - sort by `syscr`
- `c` - sort by `syscw`
- Space / Enter - refresh without changing sort key in manual-refresh mode

## Notes

- Some `/proc/<pid>/io` fields may be unreadable depending on permissions, mount options, or process lifetime races; unreadable values are treated as zero.
- PID reuse is detected with process start time, and baselines are reset when a PID is reused.
- The tools are intended for Linux systems and will not work on platforms without Linux-style `/proc` process files.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
