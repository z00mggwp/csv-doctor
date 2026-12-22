"""csv-doctor: find out what is wrong with a CSV file, and write a clean copy."""

from __future__ import annotations

import argparse
import csv
import io
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

__version__ = "0.1.0"

DELIMITERS = {",": "comma", ";": "semicolon", "\t": "tab", "|": "pipe"}
csv.field_size_limit(2**31 - 1)


class DoctorError(Exception):
    """A problem the person can fix; shown without a traceback."""


@dataclass
class Problem:
    code: str
    text: str
    lines: list[int] = field(default_factory=list)
    fixable: bool = True


@dataclass
class Table:
    encoding: str
    delimiter: str
    header: list[str]
    rows: list[list[str]]
    lines: list[int]  # file line where each row starts
    problems: list[Problem]


def decode(data: bytes) -> tuple[str, str]:
    for bom, name in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(name, errors="replace"), name
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        # These bytes are Turkish letters in cp1254 and rare Icelandic ones in cp1252.
        name = "cp1254" if any(b in data for b in (0xF0, 0xFD, 0xFE, 0xDD, 0xDE, 0xD0)) else "cp1252"
        return data.decode(name, errors="replace"), name


def guess_delimiter(text: str) -> str:
    """The delimiter that splits the first rows into the most consistent number of columns."""
    sample = "\n".join(text.splitlines()[:200])
    best, best_score = ",", 0.0
    for d in DELIMITERS:
        widths = Counter(len(r) for r in csv.reader(io.StringIO(sample, newline=""), delimiter=d) if r)
        if not widths:
            continue
        width, count = max(widths.items(), key=lambda kv: (kv[1] * (kv[0] > 1), kv[0]))
        score = 0 if width < 2 else count / sum(widths.values()) + min(width, 50) / 1000
        if score > best_score:
            best, best_score = d, score
    return best


def _merge(row: list[str], width: int, delimiter: str, column: int) -> list[str]:
    """Join the extra cells of a row that is too long back into one column."""
    extra = len(row) - width
    return [*row[:column], delimiter.join(row[column : column + extra + 1]), *row[column + extra + 1 :]]


NUMBER = re.compile(r"[+-]?(\d+|\d{1,3}([.,' ]\d{3})+)([.,]\d+)?")
DATE = re.compile(r"([0-9]{2}|[0-9]{4})([./-])([0-9]{2})\2([0-9]{2}|[0-9]{4})")


def _date_layout(value: str) -> str | None:
    """Recognize common numeric date layouts without guessing the date's locale."""
    if len(value) != 10 or (match := DATE.fullmatch(value)) is None:
        return None
    first, separator, middle, last = match.groups()
    a, b, c = int(first), int(middle), int(last)
    if len(first) == 4:
        year, month_day = a, [(b, c)]
        layout = f"YYYY{separator}MM{separator}DD"
    elif separator == ".":
        year, month_day = c, [(b, a)]
        layout = "DD.MM.YYYY"
    else:
        year, month_day = c, [(a, b), (b, a)]
        layout = f"NN{separator}NN{separator}YYYY"

    for month, day in month_day:
        try:
            date(year, month, day)
        except ValueError:
            continue
        return layout
    return None


def examine(data: bytes, delimiter: str | None = None, encoding: str | None = None) -> Table:
    if not data.strip():
        raise DoctorError("the file is empty")
    if encoding:
        try:
            text = data.decode(encoding)
        except (LookupError, UnicodeDecodeError) as e:
            raise DoctorError(f"cannot read the file as {encoding}: {e}") from None
    else:
        text, encoding = decode(data)
    problems: list[Problem] = []
    add = problems.append

    if encoding not in ("utf-8", "utf-8-sig"):
        add(Problem("encoding", f"saved as {encoding}, not UTF-8; other programs may show wrong letters"))
    if "\ufffd" in text:
        add(Problem("lost-letters", f"{text.count(chr(0xFFFD))} characters were already lost before this file was saved", fixable=False))
    if "\0" in text:
        add(Problem("null-bytes", f"{text.count(chr(0))} null bytes"))
        text = text.replace("\0", "")
    endings = [name for name, n in (("CRLF", text.count("\r\n")), ("LF", len(re.findall(r"(?<!\r)\n", text))), ("CR", len(re.findall(r"\r(?!\n)", text)))) if n]
    if len(endings) > 1:
        add(Problem("line-endings", f"mixed line endings ({' and '.join(endings)}); some programs will see broken rows"))

    first = text.split("\n", 1)[0].strip().lower()
    if re.fullmatch(r"sep=.", first):  # a hint that Excel writes and other programs read as data
        delimiter = delimiter or first[-1]
        add(Problem("sep-line", 'the first line is Excel\'s "sep=" hint, not data'))
        text = text.split("\n", 1)[1] if "\n" in text else ""
        skipped = 1
    else:
        skipped = 0
    delimiter = delimiter or guess_delimiter(text)
    if text.count('"') % 2:
        add(Problem("open-quote", "a quote is opened but never closed; rows after it may be joined together", _open_quote(text, delimiter, skipped), fixable=False))

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    raw: list[tuple[int, list[str]]] = []
    line = skipped + 1
    for row in reader:
        raw.append((line, row))
        line = reader.line_num + skipped + 1
    blank = [n for n, r in raw if not any(c.strip() for c in r)]
    raw = [(n, r) for n, r in raw if any(c.strip() for c in r)]
    if not raw:
        raise DoctorError("the file has no data")
    if blank:
        add(Problem("blank-rows", "empty rows", blank))

    header = [c.strip() for c in raw[0][1]]
    body = raw[1:]
    width = len(header)
    if header != raw[0][1]:
        add(Problem("header-spaces", "spaces around column names", [raw[0][0]]))
    trailing = 0
    while width > 1 and not header[width - 1] and all(not any(c.strip() for c in r[width - 1 :]) for _, r in body):
        width -= 1
        trailing += 1
    if trailing:
        add(Problem("empty-columns", f"{trailing} empty column{'s' if trailing > 1 else ''} at the end"))
        header = header[:width]
        body = [(n, r[:width]) for n, r in body]
    if any(not h for h in header):
        add(Problem("no-name", f"columns without a name: {', '.join(str(i + 1) for i, h in enumerate(header) if not h)}"))
        header = [h or f"column_{i + 1}" for i, h in enumerate(header)]
    doubles = [h for h, n in Counter(header).items() if n > 1]
    if doubles:
        add(Problem("same-name", f"columns with the same name: {', '.join(doubles)}"))
        header = _unique(header)

    repeated = [n for n, r in body if [c.strip() for c in r] == header]
    if repeated:
        add(Problem("repeated-header", "the header appears again between the rows (joined files?)", repeated))
        body = [(n, r) for n, r in body if [c.strip() for c in r] != header]

    # Short rows are padded. Long rows are only repaired when it is clear which cell was split.
    short = [n for n, r in body if len(r) < width]
    if short:
        add(Problem("short-rows", f"rows with fewer than {width} cells", short))
    long = [(i, n, r) for i, (n, r) in enumerate(body) if len(r) > width]
    if long:
        empty_tail = [(i, n, r) for i, n, r in long if not any(c.strip() for c in r[width:])]
        for i, n, r in empty_tail:
            body[i] = (n, r[:width])
        rest = [x for x in long if x not in empty_tail]
        if empty_tail:
            add(Problem("extra-delimiters", f"extra {DELIMITERS.get(delimiter, delimiter)}s at the end of rows", [n for _, n, _ in empty_tail]))
        column = _split_column([r for _, r in body if len(r) == width], [r for _, _, r in rest], width)
        if rest and column is not None:
            for i, n, r in rest:
                body[i] = (n, _merge(r, width, delimiter, column))
            add(Problem("unquoted", f'text in "{header[column]}" contains the delimiter but has no quotes', [n for _, n, _ in rest]))
        elif rest:
            add(Problem("long-rows", f"rows with more than {width} cells; it is not clear where the extra cell belongs", [n for _, n, _ in rest], fixable=False))
    body = [(n, r + [""] * (width - len(r))) for n, r in body]

    spaces = [n for n, r in body if any(c != c.strip() for c in r)]
    if spaces:
        add(Problem("spaces", "spaces around values", spaces))
        body = [(n, [c.strip() for c in r]) for n, r in body]
    seen: set[tuple[str, ...]] = set()
    doubled = []
    for n, r in body:
        key = tuple(r)
        if key in seen:
            doubled.append(n)
        seen.add(key)
    if doubled:
        add(Problem("duplicates", "rows that repeat an earlier row exactly (removed only with --dedupe)", doubled, fixable=False))
    for i, name in enumerate(header):
        cells = [r[i] for _, r in body if i < len(r) and r[i]]
        if any(re.fullmatch(r"\d(\.|,)\d+E\+\d{2,}", c) for c in cells):
            bad = [n for n, r in body if i < len(r) and re.fullmatch(r"\d(\.|,)\d+E\+\d{2,}", r[i])]
            add(Problem("excel-numbers", f'"{name}" has long numbers that Excel shortened (like 9.05E+11); the digits are gone from this file', bad, fixable=False))
        if len(cells) >= 5:
            odd = [n for n, r in body if i < len(r) and r[i] and not NUMBER.fullmatch(r[i])]
            if 0 < len(odd) <= max(1, len(cells) // 20):
                add(Problem("mixed-type", f'"{name}" is a number column with some text in it', odd, fixable=False))
        date_cells = [(n, layout) for n, r in body if i < len(r) and (layout := _date_layout(r[i]))]
        layouts = list(dict.fromkeys(layout for _, layout in date_cells))
        if len(layouts) > 1:
            add(Problem("mixed-date-formats", f'"{name}" mixes date formats ({", ".join(layouts)})', [n for n, _ in date_cells], fixable=False))
    return Table(encoding, delimiter, header, [r for _, r in body], [n for n, _ in body], problems)


def _open_quote(text: str, delimiter: str, skipped: int) -> list[int]:
    """Best guess for the line with the unclosed quote: the start of the row that swallowed the most lines."""
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    start, worst, at = 1, 0, 1
    for _ in reader:
        if reader.line_num - start > worst:
            worst, at = reader.line_num - start, start
        start = reader.line_num + 1
    return [at + skipped]


def _split_column(good: list[list[str]], bad: list[list[str]], width: int) -> int | None:
    """Which column was split by an unquoted delimiter? Only answers when exactly one column fits."""
    if len(good) < 3 or not bad:
        return None
    # Columns that hold only numbers or codes in good rows must look the same in repaired rows.
    numeric = [all(NUMBER.fullmatch(r[i].strip()) for r in good if r[i].strip()) and any(r[i].strip() for r in good) for i in range(width)]
    fits = []
    for column in range(width):
        if numeric[column]:
            continue
        merged = [_merge(r, width, ",", column) for r in bad]
        if all(not numeric[i] or not r[i].strip() or NUMBER.fullmatch(r[i].strip()) for r in merged for i in range(width)):
            fits.append(column)
    return fits[0] if len(fits) == 1 else None


def _unique(names: list[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        new, k = n, 2
        while new in out:
            new, k = f"{n}_{k}", k + 1
        out.append(new)
    return out


def write(table: Table, delimiter: str = ",", dedupe: bool = False, excel: bool = False) -> bytes:
    out = io.StringIO(newline="")
    w = csv.writer(out, delimiter=delimiter, lineterminator="\r\n" if excel else "\n")
    w.writerow(table.header)
    seen: set[tuple[str, ...]] = set()
    for r in table.rows:
        if dedupe:
            if tuple(r) in seen:
                continue
            seen.add(tuple(r))
        w.writerow(r)
    return out.getvalue().encode("utf-8-sig" if excel else "utf-8")


def _places(lines: list[int]) -> str:
    if not lines:
        return ""
    shown = ", ".join(map(str, lines[:8]))
    more = f" and {len(lines) - 8} more" if len(lines) > 8 else ""
    return f"  [line{'s' if len(lines) > 1 else ''} {shown}{more}]"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    p = argparse.ArgumentParser(prog="csv-doctor", description="Find out what is wrong with a CSV file. Add -o to write a clean copy.")
    p.add_argument("file", help="CSV file to check, or - to read from standard input")
    p.add_argument("-o", "--output", type=Path, help="write a repaired copy here")
    p.add_argument("--to", choices=("comma", "semicolon", "tab", "pipe"), default="comma", help="delimiter of the copy (default comma)")
    p.add_argument("--excel", action="store_true", help="make the copy open correctly in Excel (UTF-8 with a marker)")
    p.add_argument("--dedupe", action="store_true", help="drop rows that repeat an earlier row exactly")
    p.add_argument("-d", "--delimiter", help="delimiter of the input, instead of guessing")
    p.add_argument("-e", "--encoding", help="encoding of the input, instead of guessing")
    p.add_argument("--version", action="version", version=__version__)
    args = p.parse_args(argv)
    if args.delimiter:
        args.delimiter = args.delimiter.replace("\\t", "\t")
        if len(args.delimiter) != 1:
            p.error("the delimiter must be one character")
    source = None if args.file == "-" else Path(args.file)
    try:
        data = sys.stdin.buffer.read() if source is None else source.read_bytes()
        t = examine(data, args.delimiter, args.encoding)
        print(f"{source or '-'}: {len(t.rows)} rows, {len(t.header)} columns, {DELIMITERS.get(t.delimiter, t.delimiter)}, {t.encoding}")
        for x in t.problems:
            print(f"  {'fixable ' if x.fixable else 'look at '} {x.text}{_places(x.lines)}")
        if not t.problems:
            print("  No problems found.")
        blocked = [x for x in t.problems if x.code in ("open-quote", "long-rows")]
        if args.output:
            if blocked:
                raise DoctorError("no copy written: correct the open quote or long rows by hand first, so that no data ends up in the wrong column")
            if source is None:
                # Standard input may be redirected from the output file itself.
                same_file = args.output.exists() and os.path.samefile(args.output, sys.stdin.fileno())
            else:
                same_file = args.output.resolve() == source.resolve()
            if same_file:
                raise DoctorError("the output is the input file; choose another name")
            names = {v: k for k, v in DELIMITERS.items()}
            args.output.write_bytes(write(t, names[args.to], args.dedupe, args.excel))
            print(f"Wrote {args.output}")
            return 0
        return 1 if t.problems else 0
    except (DoctorError, OSError) as e:
        print(f"csv-doctor: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
