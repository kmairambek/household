# Languages and speech

The app speaks English and Russian. A person's own choice comes first, then the household's, then the
browser's, then the installation's. Record keys stay ASCII. Names and texts people typed are never translated.

## Add a language

1. Copy `frontend/src/locales/en.json` to the new language, for example `ky.json`, and translate the values.
2. Copy `household/locales/en.json` and `household/locales/messages/en.json` the same way. The first holds
   the words people use to ask for something, the second the Telegram messages.
3. Add the language to `HOUSEHOLD_LOCALES` in `.env` and rebuild.

No code changes: a test adds an invented language from files alone. `small_words` in the first file are
words that carry no subject, such as "a", "new" or "me". With them the app sees that "make me a new list"
does not say what to keep, and asks. `every_words`, `number_words` and the words for hour, day, week, month
and year let it read "every three months" itself. In `number_words` the place in the list is the number,
and a bar separates forms of the same number, as in `two|other`. Without one of the `early_words`, such as
"before", nobody is reminded early.

`npm run i18n:check` and `uv run pytest tests/v1` report anything missing. When a message matches none
of the listed words, the local model decides what it means, and it can never turn a question into a change.

## Speech

The optional speech service turns a recording into text on your own server. You read the text before it
is sent. Audio is not stored. `SPEECH_LANGUAGE_HINT` chooses the language:

| Value | What happens |
| --- | --- |
| `auto` (default) | The model detects the language. Best when family members switch languages. |
| `locale` | The person's interface language is used without detection. |
| `off` | The model detects the language, and the app sends no hint. |

The `tiny.en`, `base.en` and `small.en` models always write English.
