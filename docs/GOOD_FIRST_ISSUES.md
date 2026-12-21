# Good first issues

## 1. Notice mixed date formats

Report a column that mixes formats such as `2024-01-31` and `31.01.2024`, with line numbers.

## 2. JSON report

Add `--json` to print the problems for other tools.

## 3. Read from standard input

Accept `-` as the file name, so that `cat data.csv | csv-doctor -` works.

## 4. More encodings

Recognise cp1250 (Central European) and cp1251 (Cyrillic), with a sample row as a test for each.

## 5. Notice repeated IDs

If a column is named `id` or ends in `_id` and is almost unique, report the values that appear twice.
