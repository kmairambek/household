# Templates

A template is one JSON file with a setup: collections, pages, saved queries and reminders. The ones in
`household/templates` and the ones families give each other have the same format.

## Give your setup to somebody

1. Open **Template gallery** and choose **Make a template**.
2. Choose pages, collections and reminders. What they need to work comes along by itself.
3. Read the list of everything in the file. Names of choices, page texts and descriptions are included, so
   look for names or private notes.
4. Save the file and send it any way you like.

The file never contains entries, people, files, or which household it came from. A filter that names a person
or an entry is left out, and the screen says where.

## Add a file from somebody

Choose **Add a template from a file**, also on the very first screen. You see what it adds before anything is
saved. A file cannot change or read what you already have, touch people, access, connections or settings, or
contact another server. **Undo** in Activity takes everything back in one step.

## Write one by hand

```json
{
  "format": "household.template.v1",
  "key": "plants",
  "icon": "leaf",
  "label": { "en": "House plants", "de": "Zimmerpflanzen" },
  "operations": [
    {
      "op": "schema.put_type",
      "key": "plant",
      "definition": {
        "label": "$t:plant",
        "plural": "$t:plants",
        "title_field": "name",
        "fields": [
          { "key": "name", "label": "$t:name", "kind": "text", "required": true },
          { "key": "watered", "label": "$t:watered", "kind": "date" }
        ]
      }
    },
    {
      "op": "workflow.put",
      "key": "water_plants",
      "definition": {
        "label": "$t:water",
        "type_key": "plant",
        "date_field": "watered",
        "schedule": "every",
        "every": { "count": 3, "unit": "day" },
        "recipients": "household"
      }
    }
  ],
  "strings": {
    "en": { "plant": "Plant", "plants": "Plants", "name": "Name", "watered": "Watered", "water": "Water" },
    "de": { "plant": "Pflanze", "plants": "Pflanzen", "name": "Name", "watered": "Gegossen", "water": "Giessen" }
  }
}
```

- `operations` are the same operations as everywhere in the app; `contracts/household.v1.schema.json` lists
  their parts. Only `schema.put_type`, `schema.put_relation`, `query.save`, `ui.put_page` and `workflow.put`
  are allowed.
- `$t:name` takes the words from `strings`. A missing language falls back to English, then to the first one.
  Without `strings`, write the words directly.
- `samples` may hold `records.create` and `records.link`. They are added only when somebody asks for examples.
  `$date:today+7` is a date counted from the day the template is added.
- Keys only have to be unique inside the file. Everything a file mentions has to be in it.
- A file can have 150 operations, 50 samples and 200 KB.

Put a file into `household/templates`, named after its `key`, to ship it with your own installation.
