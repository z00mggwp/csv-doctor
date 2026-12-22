import contextlib
import csv
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import csv_doctor as cd


def look(text, **kw):
    t = cd.examine(text.encode() if isinstance(text, str) else text, **kw)
    return t, {p.code: p for p in t.problems}


class Examine(unittest.TestCase):
    def test_clean_file(self):
        t, p = look('id,name\n1,Ada\n2,"Ben, Jr."\n3,"two\nlines"\n4,Cem\n')
        self.assertEqual(p, {})
        self.assertEqual(t.rows[2], ["3", "two\nlines"])
        self.assertEqual(t.lines, [2, 3, 4, 6])

    def test_delimiters_and_encodings(self):
        for d in ",;\t|":
            t, _ = look(f"a{d}b{d}c\n1{d}2{d}3\n4{d}5{d}6\n")
            self.assertEqual((t.delimiter, t.header), (d, ["a", "b", "c"]))
        self.assertEqual(look("ad;tutar\nAda;1,5\nBen;2,5\n")[0].delimiter, ";")
        t, p = look("şehir,ağaç\nMuş,3\n".encode("cp1254"))
        self.assertEqual((t.encoding, t.header), ("cp1254", ["şehir", "ağaç"]))
        self.assertIn("encoding", p)
        self.assertEqual(look("a\tb\n1\t2\n".encode("utf-16"))[0].rows, [["1", "2"]])

    def test_header_problems(self):
        t, p = look(" id ,name,name,,\n1,a,b,,\n")
        self.assertEqual(t.header, ["id", "name", "name_2"])
        self.assertEqual(set(p), {"header-spaces", "empty-columns", "same-name"})
        t, p = look("id,,x\n1,2,3\n")
        self.assertEqual(t.header, ["id", "column_2", "x"])

    def test_mixed_date_formats_report_original_lines(self):
        source = 'sep=;\nwhen;note\n2024-01-31;"two\nlines"\n\n31.01.2024;ok\n31.02.2024;invalid\n'
        table, problems = look(source)
        problem = problems["mixed-date-formats"]
        self.assertIn('"when"', problem.text)
        self.assertIn("YYYY-MM-DD", problem.text)
        self.assertIn("DD.MM.YYYY", problem.text)
        self.assertEqual(problem.lines, [3, 6])
        self.assertFalse(problem.fixable)
        self.assertEqual([row[0] for row in table.rows], ["2024-01-31", "31.01.2024", "31.02.2024"])

    def test_valid_date_formats_are_compared_per_column(self):
        _, problems = look("a,b\n2024-01-31,31.01.2024\n2024-02-29,29.02.2024\n2023-02-29,29.02.2023\n")
        self.assertNotIn("mixed-date-formats", problems)
        _, problems = look("date,id\n2023-02-28,1\n29.02.2023,2\n,3\n")
        self.assertNotIn("mixed-date-formats", problems)

    def test_mixed_date_formats_allow_common_numeric_separators(self):
        _, problems = look("date,id\n2024/01/31,1\n01/31/2024,2\n31/01/2024,3\n")
        problem = problems["mixed-date-formats"]
        self.assertIn("YYYY/MM/DD", problem.text)
        self.assertIn("NN/NN/YYYY", problem.text)
        self.assertEqual(problem.lines, [2, 3, 4])

    def test_row_problems(self):
        t, p = look("a,b,c\n1,2\n\n3,4,5,,\na,b,c\n 6 ,7,8\n6,7,8\n")
        self.assertEqual(t.rows, [["1", "2", ""], ["3", "4", "5"], ["6", "7", "8"], ["6", "7", "8"]])
        self.assertEqual({k: v.lines for k, v in p.items()}, {"blank-rows": [3], "short-rows": [2], "extra-delimiters": [4], "repeated-header": [5], "spaces": [6], "duplicates": [7]})

    def test_unquoted_delimiter_is_repaired_only_when_certain(self):
        good = "id,name,price\n1,Ada,10\n2,Ben,20\n3,Cem,30\n"
        t, p = look(good + "4,Smith, John,40\n")
        self.assertEqual(t.rows[3], ["4", "Smith, John", "40"])
        self.assertIn("unquoted", p)
        t, p = look("a,b\nx,y\nx,z\nx,w\nq,r,s\n")
        self.assertFalse(p["long-rows"].fixable)

    def test_other_signs_of_trouble(self):
        _, p = look('a,b\n1,2\n3,"open\n4,5\n6,7\n')
        self.assertEqual(p["open-quote"].lines, [3])
        self.assertIn("line-endings", look("a,b\r\n1,2\n")[1])
        t, p = look("sep=;\na;b\n1;2\n")
        self.assertEqual((t.header, t.lines), (["a", "b"], [3]))
        rows = "".join(f"{i},{i}\n" for i in range(30))
        _, p = look("n,phone\n" + rows + "x,9.05E+11\n")
        self.assertEqual((p["excel-numbers"].lines, p["mixed-type"].lines), ([32], [32]))
        for bad in (b"", b" \n\n"):
            with self.assertRaises(cd.DoctorError):
                cd.examine(bad)


class Cli(unittest.TestCase):
    def test_mixed_date_formats_are_reported_but_not_rewritten(self):
        with tempfile.TemporaryDirectory() as d:
            data = b"date,id\n2024-01-31,1\n31.01.2024,2\n"
            command = [sys.executable, cd.__file__, "-"]
            report = subprocess.run(command, input=data, cwd=d, capture_output=True, check=False)
            self.assertEqual(report.returncode, 1)
            self.assertIn(b'mixes date formats', report.stdout)
            self.assertIn(b'[lines 2, 3]', report.stdout)
            result = subprocess.run([*command, "-o", "clean.csv"], input=data, cwd=d, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(Path(d, "clean.csv").read_bytes(), data)

    def test_stdin(self):
        with tempfile.TemporaryDirectory() as d:
            cmd = [sys.executable, cd.__file__, "-"]
            clean = "id,name\n1,Ada\n".encode("utf-8-sig")
            result = subprocess.run(cmd, input=clean, cwd=d, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0)
            self.assertIn(b"comma, utf-8-sig", result.stdout)
            self.assertIn(b"No problems found.", result.stdout)
            self.assertFalse(Path(d, "-").exists())

            data = "id;name\r\n1;Café\n".encode("cp1252")
            result = subprocess.run(cmd, input=data, cwd=d, capture_output=True, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"semicolon, cp1252", result.stdout)
            self.assertIn(b"mixed line endings", result.stdout)

            # The byte for ð would otherwise trigger the cp1254 heuristic.
            data = "id;name\n1; Guðrún \n".encode("cp1252")
            result = subprocess.run(
                [*cmd, "--encoding", "cp1252", "-o", "clean.csv"], input=data, cwd=d, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 0)
            self.assertIn(b"Wrote clean.csv", result.stdout)
            self.assertEqual(Path(d, "clean.csv").read_bytes(), "id,name\n1,Guðrún\n".encode())

    def test_empty_stdin_and_literal_dash_file(self):
        with tempfile.TemporaryDirectory() as d:
            cmd = [sys.executable, cd.__file__]
            dash = Path(d, "-")
            dash.write_bytes(b"")
            empty = subprocess.run([*cmd, "./-"], cwd=d, capture_output=True, input=b"id\n1\n", check=False)
            self.assertEqual(empty.returncode, 2)
            self.assertIn(b"the file is empty", empty.stderr)
            dash.write_bytes(b"id\n1\n")
            result = subprocess.run([*cmd, "-", "-o", "clean.csv"], cwd=d, capture_output=True, input=b"", check=False)
            self.assertEqual((result.returncode, result.stderr), (empty.returncode, empty.stderr))
            self.assertFalse(Path(d, "clean.csv").exists())

    def test_redirected_stdin_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "in.csv")
            src.write_bytes(b"id,name\n1, Ada \n")
            with src.open("rb") as stream:
                result = subprocess.run(
                    [sys.executable, cd.__file__, "-", "-o", "in.csv"],
                    stdin=stream, cwd=d, capture_output=True, check=False,
                )
            self.assertEqual(result.returncode, 2)
            self.assertIn(b"the output is the input file", result.stderr)
            self.assertEqual(src.read_bytes(), b"id,name\n1, Ada \n")

    def test_repair(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d, "in.csv"), Path(d, "out.csv")

            def cli(*args):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                    return cd.main([str(a) for a in args]), buf.getvalue()

            src.write_bytes("ad;şehir\n Ada ;Muş\nAda;Muş\n".encode("cp1254"))
            self.assertEqual(cli(src)[0], 1)
            self.assertEqual(cli(src, "-o", out, "--dedupe", "--excel")[0], 0)
            self.assertEqual(out.read_bytes(), "ad,şehir\r\nAda,Muş\r\n".encode("utf-8-sig"))
            self.assertEqual(cli(src, "-o", src)[0], 2)
            src.write_text('a,b\n1,"x\n2,3\n', "utf-8")
            out.unlink()
            code, text = cli(src, "-o", out)
            self.assertEqual((code, out.exists()), (2, False))
            self.assertIn("by hand", text)

    def test_written_files_are_clean(self):
        t, _ = look('a;b\n"x;y";"say ""hi"""\n1;"l1\nl2"\n')
        again = cd.examine(cd.write(t))
        self.assertEqual((again.rows, again.problems), (t.rows, []))
        self.assertEqual(list(csv.reader(io.StringIO(cd.write(t).decode(), newline="")))[1:], t.rows)


if __name__ == "__main__":
    unittest.main()
