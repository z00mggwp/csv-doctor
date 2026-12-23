> **Note:** This project is no longer actively developed. The code and releases stay available.

# csv-doctor

[![CI](https://github.com/z00mggwp/csv-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/z00mggwp/csv-doctor/actions/workflows/ci.yml)

**"Import failed on row 4,812." Find out why, with line numbers, and get a clean copy.**

```sh
pip install git+https://github.com/z00mggwp/csv-doctor

csv-doctor customers.csv                 # what is wrong?
csv-doctor customers.csv -o clean.csv    # repair what can be repaired safely
cat customers.csv | csv-doctor - -o clean.csv  # read from standard input
```

```
customers.csv: 5210 rows, 6 columns, semicolon, cp1254
  fixable  saved as cp1254, not UTF-8; other programs may show wrong letters
  fixable  text in "address" contains the delimiter but has no quotes  [lines 88, 4812]
  fixable  the header appears again between the rows (joined files?)  [line 2601]
  look at  "phone" has long numbers that Excel shortened (like 9.05E+11); the digits are gone from this file  [lines 17, 18]
```

## What it checks

- Encoding, lost characters, null bytes, mixed line endings, Excel's `sep=` line
- Rows that are too short or too long, blank rows, repeated headers, unclosed quotes
- Columns with no name, the same name, or nothing in them
- Spaces around values, exact duplicate rows
- Numbers that Excel shortened, and stray text in number columns
- Mixed numeric date formats in a column, with the original line numbers

## It does not guess with your data

A row with too many cells is repaired only when exactly one column fits. If that is not clear, or a quote is never closed, it shows you the line and writes no copy. Problems marked `look at` are never changed. Your file is never modified.

The date check compares calendar-valid layouts such as `YYYY-MM-DD`, `YYYY/MM/DD`,
and `DD.MM.YYYY`. A year-last slash or dash layout is shown as `NN/NN/YYYY` or
`NN-NN-YYYY` rather than guessing which field is the day. Dates are not converted.

## Options

- `-` instead of a filename: read standard input with the same encoding detection as a file. Use `./-` for a file named `-`.
- `--excel`: the copy opens in Excel with correct letters
- `--to semicolon`: choose the delimiter of the copy
- `--dedupe`: drop exact duplicate rows
- `-d ";"` and `-e cp1250`: say what the input is, instead of letting it guess

Without `-o`, the exit code is 1 when problems are found, so you can use it in scripts. The whole file is read into memory. Python 3.10+, no dependencies.

## License

MIT
