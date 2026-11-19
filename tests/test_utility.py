"""Calculator, unit conversion, dates and Notepad notes. Offline; notes go to a temp folder.
Run all tests:  .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jarvis.config import settings
from jarvis.tools import registry
from jarvis.tools.utility import calculate, convert_units, date_calc, evaluate, note_path, notepad_read, notepad_write


class Calculator(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(evaluate(text)[1], expected, text)

    def test_arithmetic(self):
        self.check("2+2", "4")
        self.check("12*(3+4)", "84")
        self.check("2(3+4)", "14")
        self.check("10/4", "2.5")
        self.check("7 // 2", "3")
        self.check("10 mod 3", "1")
        self.check("-3^2", "-9")
        self.check("1,250,000 / 4", "312,500")
        self.check("0.1 + 0.2", "0.3")

    def test_words(self):
        self.check("what's 5 plus 3 times 2", "11")
        self.check("calculate 100 divided by 8", "12.5")
        self.check("6 into 7", "42")
        self.check("4 x 5", "20")
        self.check("9 squared", "81")
        self.check("2 to the power of 10", "1,024")
        self.check("square root of 144", "12")
        self.check("factorial 5", "120")
        self.check("factorial of 6", "720")

    def test_percent(self):
        self.check("15% of 240", "36")
        self.check("18 percent of 1200", "216")
        self.check("1200 + 18%", "1,416")
        self.check("500 - 10%", "450")
        self.check("1200 * 18%", "216")

    def test_functions(self):
        self.check("sqrt 2", "1.414213562")
        self.check("sin 30", "0.5")
        self.check("log 1000", "3")
        self.check("ln(e)", "1")
        self.check("pi*3^2", "28.27433388")
        self.check("round(2.567, 2)", "2.57")

    def test_refuses_code_and_abuse(self):
        for bad in ("__import__('os').system('calc')", "open('x')", "().__class__", "lambda: 1",
                    "[x for x in range(9)]", "9**9**9", "10**100000", "factorial 100000", "hello", ""):
            with self.assertRaises(ValueError, msg=bad):
                evaluate(bad)
        self.assertTrue(calculate("1/0").startswith("ERROR: can't divide by zero"))

    def test_tool_output(self):
        self.assertEqual(calculate("2^10"), "2^10 = 1,024")


class Units(unittest.TestCase):
    def test_convert(self):
        self.assertEqual(convert_units(5, "km", "miles"), "5 km = 3.1069 miles")
        self.assertEqual(convert_units(100, "celsius", "fahrenheit"), "100 °C = 212 °F")
        self.assertEqual(convert_units(98.6, "°F", "C"), "98.6 °F = 37 °C")
        self.assertEqual(convert_units(2, "GB", "MB"), "2 GB = 2,048 MB")
        self.assertEqual(convert_units(1, "acre", "sq ft"), "1 acre = 43,560 sq ft")
        self.assertEqual(convert_units(60, "mph", "km/h"), "60 mph = 96.5606 km/h")

    def test_bad_units(self):
        self.assertIn("can't convert", convert_units(5, "km", "kg"))
        self.assertIn("don't know the unit", convert_units(5, "km", "parsecs"))


class Dates(unittest.TestCase):
    def test_add_days(self):
        target = date.today() + timedelta(days=45)
        self.assertIn(f"{target:%A %d %B %Y}", date_calc(add_days=45))
        self.assertIn("Sunday 01 March 2026", date_calc("2026-02-01", add_days=28))

    def test_between(self):
        self.assertIn("364 days (52 weeks)", date_calc("2026-01-01", "2026-12-31"))
        self.assertIn("ago", date_calc("2026-12-31", "2026-01-01"))
        self.assertIn("days", date_calc(end="christmas"))
        self.assertTrue(date_calc(end="the 32nd of smarch").startswith("ERROR"))


class WebAndWeather(unittest.TestCase):
    def test_geocode_prefers_the_real_city(self):
        from unittest import mock

        from jarvis.tools import utility

        hits = [{"name": "Hubli", "admin1": "Maharashtra", "country": "India"},
                {"name": "Hubballi", "admin1": "Karnataka", "country": "India", "population": 943788},
                {"name": "Hubli", "admin1": "Bern", "country": "Switzerland"}]
        fake = mock.Mock(json=lambda: {"results": hits})
        utility._GEO_CACHE.clear()
        with mock.patch.object(utility.httpx, "get", return_value=fake) as get:
            self.assertEqual(utility._geocode("Hubli")["name"], "Hubballi")
            self.assertEqual(utility._geocode("Hubli, India")["name"], "Hubballi")
            self.assertEqual(utility._geocode("Hubli, Switzerland")["country"], "Switzerland")
            calls = get.call_count
            utility._geocode("hubli,  india")          # same place again: answered from the cache
            self.assertEqual(get.call_count, calls)
        utility._GEO_CACHE.clear()

    def test_ads_are_filtered(self):
        from jarvis.tools.web import AD_URL

        self.assertTrue(AD_URL.search("https://www.bing.com/aclick?ld=e8WUeZa"))
        self.assertTrue(AD_URL.search("https://duckduckgo.com/y.js?ad_domain=x"))
        self.assertFalse(AD_URL.search("https://open-meteo.com/en/docs"))


class Notepad(unittest.TestCase):
    def setUp(self):
        self.old = settings.notes_dir
        self.tmp = Path(tempfile.mkdtemp())
        settings.notes_dir = self.tmp / "JARVIS Notes"

    def tearDown(self):
        settings.notes_dir = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_write_append_never_overwrite(self):
        out = notepad_write("milk\neggs", "Shopping list", open_in_notepad=False)
        self.assertTrue(out.startswith("Saved"), out)
        p = settings.notes_dir / "Shopping list.txt"
        self.assertEqual(p.read_text(encoding="utf-8"), "milk\neggs\n")
        notepad_write("bread", "Shopping list", mode="append", open_in_notepad=False)
        self.assertEqual(p.read_text(encoding="utf-8"), "milk\neggs\n\nbread\n")
        notepad_write("other", "Shopping list", open_in_notepad=False)  # mode new: keeps the original
        self.assertTrue((settings.notes_dir / "Shopping list (2).txt").exists())
        self.assertIn("bread", p.read_text(encoding="utf-8"))

    def test_replace_needs_approval(self):
        notepad_write("a", "Plan", open_in_notepad=False)
        tool = registry.tools["notepad_write"]
        self.assertEqual(tool.risk_for({"title": "Plan", "text": "b", "mode": "replace"}), "confirm")
        self.assertEqual(tool.risk_for({"title": "Plan", "text": "b", "mode": "append"}), "safe")
        self.assertEqual(tool.risk_for({"title": "Brand new", "text": "b", "mode": "replace"}), "safe")

    def test_titles_cannot_escape_the_folder(self):
        base = settings.notes_dir.resolve()
        for title in ("../../evil", r"..\..\Windows\win.ini", "C:\\Users\\x", "a/b/c", "CON", "..", "   "):
            self.assertEqual(note_path(title).parent, base, title)
        self.assertEqual(note_path("report.txt").name, "report.txt")
        self.assertEqual(note_path("CON").name, "_CON.txt")

    def test_read_saved_note(self):
        notepad_write("remember the milk", "Errands", open_in_notepad=False)
        self.assertIn("remember the milk", notepad_read("errands"))


if __name__ == "__main__":
    unittest.main()
