"""The instant (model-free) paths for the new tools, and that they don't steal requests meant for the model."""
import unittest

from jarvis.agent import reflex


def intent(text):
    d = reflex.decide(text)
    return d.intent if d else None


class UtilityReflex(unittest.TestCase):
    def test_maths(self):
        for text in ("what's 15% of 240", "25*4+3", "calculate 1,000 + 5", "sqrt 144", "2^10",
                     "hey jarvis what is 12 times 12", "how much is 1200 + 18%"):
            self.assertEqual(intent(text), "calculate", text)
        d = reflex.decide("what's 15% of 240")
        self.assertEqual(reflex.summarize(d, ["(15/100)*240 = 36"]), "15% of 240 = 36")

    def test_convert_and_dates(self):
        self.assertEqual(intent("convert 5 km to miles"), "convert")
        self.assertEqual(intent("what is 100 fahrenheit in celsius"), "convert")
        self.assertEqual(intent("how many days until christmas"), "date_calc")

    def test_notepad_dictation_vs_compose(self):
        d = reflex.decide("write milk, eggs and bread in notepad")
        self.assertEqual(d.intent, "notepad_write")
        self.assertEqual(d.steps[0].args["text"], "milk, eggs and bread")
        self.assertIsNone(reflex.decide("write a poem about rain in notepad"))  # the model composes it
        self.assertIsNone(reflex.decide("write whatever you think is right in notepad"))

    def test_web_search_questions_go_to_the_model(self):
        self.assertIsNone(reflex.decide("Search the web: what is the latest stable Python version?"))
        self.assertIsNone(reflex.decide("look up who won the match yesterday"))
        self.assertIsNone(reflex.decide("search for is python faster than go"))
        d = reflex.decide("google best biryani in hubli")
        self.assertEqual(d.intent, "web_search_open")
        self.assertEqual(d.steps[0].args["url"], "best biryani in hubli")
        self.assertEqual(reflex.decide("search the web for python 3.14 release notes").steps[0].args["url"],
                         "python 3.14 release notes")

    def test_two_questions_are_not_one_weather_command(self):
        # found by the live pipeline: the city came out as "hubli, and how many days until christmas"
        self.assertNotEqual(intent("What's the weather in Hubli, and how many days until Christmas?"), "weather")
        self.assertEqual(intent("what's the weather in Hubli"), "weather")

    def test_leaves_the_rest_to_the_model(self):
        for text in ("remind me in 5 minutes to stretch", "what's the EMI on 5 lakh at 9% for 3 years",
                     "tell me about the 2 towers", "is 5 km a long run", "convert this file to pdf"):
            self.assertNotIn(intent(text), {"calculate", "convert", "date_calc", "notepad_write"}, text)
        self.assertEqual(intent("remind me in 5 minutes to stretch"), "set_reminder")


if __name__ == "__main__":
    unittest.main()
