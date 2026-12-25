# Level check questions

An admin sends a `.json` file in the bot: **Lists → Level check questions**.
A grade and subject appear to parents once they have at least 8 questions. Until then the button is hidden.

A qualified teacher must approve the questions. Put their name in `approved_by`.

```json
{
  "approved_by": "Name of the teacher",
  "questions": [
    {
      "subject": "Mathematics",
      "grade": 5,
      "topic": {"en": "Fractions", "am": "ክፍልፋዮች", "om": "Firaakshinii"},
      "text": {"en": "What is 1/2 + 1/4?", "am": "1/2 + 1/4 ስንት ነው?", "om": "1/2 + 1/4 meeqa?"},
      "options": {"en": ["2/6", "3/4", "1/8"], "am": ["2/6", "3/4", "1/8"], "om": ["2/6", "3/4", "1/8"]},
      "correct": 1
    }
  ]
}
```

- `subject` is the English name of a subject in the bot, and `grade` is a number.
- `correct` counts from 0, so `1` is the second option.
- Every text is needed in all three languages, with the same number of options (2 to 6).
- If anything is wrong, nothing is loaded and the bot says what to fix.
