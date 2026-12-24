# Meeting actions

Turn a meeting transcript into actions with an owner, a date and the exact quote.

![Actions from a meeting, each with an owner, a date, the exact quote and what to check](docs/images/main.png)

## What it does

For teams that have a transcript of a meeting and want to know who agreed to do what. Add the transcript, and get:

- **Actions** with an owner, a due date, the exact quote and its line in the transcript.
- **Decisions**, also with their quotes.
- **What to check**: nobody took it, the date can be read in two ways, the owner answered with another day, the
  promise has a condition.
- **Follow-up**: correct an action, mark it as done, or say that it is not an action. Filter by owner.
- **Exports**: a calendar file, a Markdown report and a CSV table.

It reads plain text (`Name: words`, or a line with name and time above the words), WebVTT and SRT.

## How it works

```
transcript ──► turns of each speaker ──► word rules ──► actions and decisions ──► people correct and follow up
               (captions are joined)     requests,       owner, date, quote,        ▲
                                         promises,       what to check              │
                                         replies                                    │
                     optional: AI ──► quote, owner and date checked in code ────────┘
```

1. The text is split into turns. Captions of one speaker are joined, so that sentences stay whole.
2. Word rules find requests ("Tom, can you…"), promises ("I'll…"), open tasks ("someone needs to…"), labels
   ("ACTION: …") and decisions ("we agreed…").
3. A reply within two turns settles a request. "Sure" confirms it, "Sorry, I'm on leave" declines it, and "by Monday"
   moves its date.
4. Dates are worked out from the day of the meeting. "Next Friday" is the Friday of the following calendar week.
   `3/7` gets no date, because it can mean March or July.

## Where AI is used, and how it is checked

The rules above work without AI. A person can press "Look for more with AI", for actions that are phrased less
directly. The whole transcript is then sent to Claude. Code checks each finding:

- Its quote must stand on the line it names. Otherwise the finding is left out and listed as failed.
- Its owner must be one of the participants. Otherwise there is no owner, and a note says who was suggested.
- Its deadline must be words from the transcript. Code turns them into a date, not the model.

Where the AI and the rules disagree about an owner or a date, a note says so. Actions that a person changed stay as
they are. If the AI is switched off or fails, the page says why and everything found by the rules stays.

The checks were tested with prepared answers, good and bad. Output of the live model has not been tried. There is no
labelled set of real meetings either, so there is no number for how many actions the rules miss.

## Try it with the API

Create a key on the account page, then add a meeting:

```sh
curl http://127.0.0.1:8000/api/v1/meeting-actions/meetings \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"title": "Sync", "meeting_date": "2026-06-09",
       "transcript": "Maya: Tom, can you fix the login bug by Friday?\nTom: Sure, will do."}'
```

```json
{"id": "01a2a69a-edda-7d7f-80f0-ea5b0ed229c8", "title": "Sync", "status": "working", "items": [], …}
```

Read it a moment later:

```sh
curl http://127.0.0.1:8000/api/v1/meeting-actions/meetings/$ID -H "Authorization: Bearer $KEY"
```

```json
{"status": "ready", "open_actions": 1, "participants": ["Maya", "Tom"],
 "items": [{"kind": "action", "text": "Fix the login bug by Friday", "owner": "Tom", "due": "2026-06-12",
            "due_phrase": "Friday", "status": "confirmed", "line": 1,
            "quote": "Tom, can you fix the login bug by Friday?", "notes": [], "source": "rules", …}], …}
```

And as a report:

```sh
curl http://127.0.0.1:8000/api/v1/meeting-actions/meetings/$ID/report.md -H "Authorization: Bearer $KEY"
```

```
# Sync

Meeting on Tue 9 Jun 2026

## Actions (1)

- [ ] **Tom**: Fix the login bug by Friday
  - Due: Fri 12 Jun 2026 (“Friday”). Status: confirmed. Found by: rules.
  - Line 1: “Tom, can you fix the login bug by Friday?”
```

## Limits

- The rules read **English**. Names may be in any script, but words in other languages are not understood.
- Rules miss indirect wording ("it would be great if…") and sometimes take small talk for an action. Read the quote.
- A speaker's name must start with a capital letter, or be in a script without capitals. A line such as `maya: hello`
  is read as more words of the person before. So are names with other signs, such as `Chen, Maya:`. Check the owners.
- In plain text, a line that starts with a capitalised word and a colon, such as `Budget: …`, looks like a speaker.
- "By the 15th" and "in three months" are not turned into dates. The words stay in the action.
- Working days do not take public holidays into account.
- Up to 500,000 characters, 200 people and 1,000 actions in one transcript. The AI reads up to 200,000 characters.
- Files must be UTF-8 text. Save a Word document as plain text first.
- The calendar file is a copy. Import it again after changes; an event that is done or deleted has to be removed by hand.

## Data and privacy

- **Stored**: the transcript, title, date, names of the people who did not speak, the actions and decisions, and the
  email address of who added the meeting or last changed an action.
- **Who sees it**: everyone in the organization, and its API keys. Tell people before you add a confidential meeting.
- **How long**: until somebody deletes the meeting. Nothing is deleted by age.
- **Sent to Anthropic**: the whole transcript with the names, only when somebody presses the AI button.
- **Deleting a meeting** removes the transcript with everything found in it, at once and for everyone. Database
  backups keep it until they expire, after 14 days in the standard setup.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/meeting_actions/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
