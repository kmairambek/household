# Test the complete local flow

Run `python3 scripts/local.py up --lan --skip-pull` from the project after installing the model, or `python3 scripts/local.py up --simulator --no-voice --lan` for deterministic tests without model downloads. Voice is included by default and downloads its multilingual base model on first start. Docker data persists across restarts. The installer prints the device URL and saves account credentials in `.local/LOCAL-ACCESS.md`, with mode 0600 in a mode 0700 folder. This file is excluded from both Git and Docker builds.

Local network mode uses HTTP development cookies. Use it only on your trusted test network; use the HTTPS production recipe for access beyond that network. Your computer must remain awake and reachable. If its LAN address changes, rerun with `--lan` to refresh the allowed host and origin. OS firewall settings may still block another device; no router ports are opened automatically.

## Accounts and sharing

1. Open `http://127.0.0.1:8088` and sign in as `demo.owner` using the generated password. Maple House contains sample tasks, groceries, meals and expenses. Edit a row and add an entry through its form.
2. Open another browser profile or another device using the printed LAN address. Sign in as `demo.adult`. Shared entries appear after the next refresh. A regular tab in the same browser shares the login cookie; use separate profiles for different people.
3. Sign in as `demo.viewer` in another profile. Verify read-only tables and data questions; write attempts are rejected by the server.
4. In **Household**, create a `member` invitation. Open the invitation link in a fresh profile, create a new account, and join the existing household. Invitations expire after seven days, are single-use, and can be revoked.
5. Switch the owner to **Weekend cabin**. It starts empty and has a separate assistant configuration. Create an application there and switch back; Maple House remains separate. The same account can also create another household.
6. In **Account**, find the second device session and sign it out. It loses access on its next request. Change the account password to keep the current session and invalidate others. The saved credentials file will then contain the old password for that user; it is a setup receipt, not a password manager.

## AI end to end

In **Connections**, select **Local Ollama**, choose an installed model, save, and press **Check connection**. `qwen3:8b` is the tested default; `qwen3:4b` remains a smaller optional model. The check proves reachability and installed metadata; send a message to test generation.

- “Create a reading list with title, author and rating, with a table and an entry form.”
- “Add The Hobbit by J.R.R. Tolkien to the reading list.”
- “How many books are in the reading list?”
- “Set The Hobbit rating to 5.”

Open the generated page, verify data, and undo the latest committed edit in Activity. Model requests can take tens of seconds. Invalid plans leave no partial writes; use the retained retry when a network failure has an uncertain outcome.

For repeatable offline tests, select **Deterministic simulator / Built-in scenario simulator**. Try “Create a grocery list”, “Add bread to groceries”, “Show groceries”, and “Mark bread bought in groceries”. The simulator has finite scenarios and says when a request is unsupported. A running local Ollama model handles broader requests after this Codex task ends.

## Speak a household command

Open the assistant on any page and choose **Record** or **Upload audio**. Stop recording to transcribe, review the editable draft, then **Send**. The transcript uses the same AI command path as typed text: add an entry, read current values, change a value, or delete an entry. Deletion archives the record and can be undone from Activity. Transcription itself does not commit a change.

Try the reading-list requests above, then “Delete The Hobbit from the reading list.” Name the list and record clearly when several lists exist. The assistant can also create or update supported pages and forms through the kernel's typed operations. Model interpretation can be imperfect; inspect the applied result and use Undo when needed.

Audio is processed by the local speech container, limited to two minutes and 8 MB, and is not saved. WAV, MP3, M4A, WebM, Ogg, AAC and FLAC are supported. Clips with no detected speech or invalid audio return a retryable error. A busy service accepts one inference at a time.

Microphone recording requires localhost or trusted HTTPS. On the HTTP LAN address, use audio upload; for direct microphone recording from a phone, use the HTTPS deployment recipe. This is a [browser secure-context requirement](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia), not a household permission setting.

On mobile, **Ask your household** remains available across pages. Close the panel to navigate while the AI works; the launcher shows **AI working** and then **Reply ready**. Opening it restores the conversation. Switching household, account or role clears that private conversation context. Closing the panel cancels an active microphone recording or transcription but keeps an already submitted AI request running.

## Outside connections

In **Connections**, create a read/write token, copy it once, and use the [SDK integration flow](integrations.md). Revoke it and verify subsequent calls fail. Tokens belong to their creator's membership in one household; switching the browser to a different household does not retarget an existing token.

The **Local integration receiver** webhook is preconfigured in Maple House. Press **Send test**, wait for the worker, and refresh deliveries. Delivered events are inspectable at `http://127.0.0.1:8099/events`; the receiver verifies the signature and deduplicates delivery IDs. It runs only under Compose's `local` profile and is bound to loopback.

Restart with `python3 scripts/local.py down` then `python3 scripts/local.py up --skip-pull`. Sign in with the same account, inspect your saved entries, and check assistant replies. This tests database persistence, not just a live browser's state.

## Test review round 2

1. Sign in at `http://localhost:8088`. In Appearance choose Russian, navigate through pages, and refresh a space/record URL. Set a household timezone and currency in Household settings. Your language preference follows the account; changing currency changes display, not stored values.
2. In a collection, export a CSV, then import a small file whose first line holds the names of the fields. Open the created record from Search. A malformed CSV must leave all rows unchanged. A file may hold 5,000 rows and is one change, so one **Undo** takes it back.
3. Create a collection with a "Photos, videos or files" field and add a photo and a video from a phone. Open them from the gallery, take one out, and undo that in Activity. The scanner may need a few minutes at first startup. A viewer can download permitted files but cannot upload/archive them; another household cannot access the URL.
4. In Account, add a passkey using the device prompt and your current password, sign out, and use the passkey login. Local setup accepts the `localhost:8088` origin; LAN IPs and remote mobile devices need a configured hostname and trusted HTTPS. Keep the password available for recovery.
5. Ask the assistant to create a reminder for an existing collection, specifying a date field, a relative offset, or a weekly weekday. Date/relative rules can look ahead; weekly rules emit on the selected local weekday. The kernel SDK also exposes these definitions through `workflow.put`. Inbox links open the originating record.
6. While an assistant request runs, follow its stage indicator and change pages on a narrow/mobile screen. The request and conversation stay available. Voice input produces an editable transcript; sending it enters the same authorized CRUD flow as typing.
7. On a trusted device, explicitly enable offline reading in Appearance, visit a collection, and disconnect the network. The cached shell and last permitted data are readable with their saved time; writes require reconnection. Reconnect before switching accounts or households. Logout clears the local copy.

For a multilingual real-model check, use a separate QA household with Russian selected and try “Создай список покупок с названием, количеством и отметкой куплено”, “Добавь молоко в список покупок”, and “Сколько покупок в списке?”. The last question must produce no ChangeSet. Unsupported languages remain read-only; adding a UI translation alone does not authorize new command words.
