# Runbook: the booking calendar

Clio's `get_available_slots` tool (story 12.2, [ADR 10](adr/0010-tools-and-mcp-on-both-sides.md), AD-32 in the
[spine](architecture-spine.md)) offers a few free slots of a calendar Nestor dedicates to bookings and links his
Google booking page, where the visitor books. It reads that calendar through Google's Calendar MCP server, with an
OAuth grant that holds only a free/busy scope: Google refuses any write, and the adapter keeps start and end times
only. Until every setting below is set on the instance, the tool reads nothing and gives the booking page alone (or,
without a booking page, points to the contact form).

This is done once, by Nestor, outside the repository. No value below is ever committed or set in CI: the
evaluations use a fixed calendar and an example booking page.

## 1. The booking calendar and its booking page

1. In Google Calendar, with the account that will own the bookings, create a new calendar (Settings, "Add calendar",
   "Create new calendar"), for example "Bookings". Use it only for bookings.
2. Create an appointment schedule (Google Calendar's booking page) on that calendar: "Create", "Appointment
   schedule", and choose the new calendar as the one bookings go to. Set:
   - the duration of an appointment: the same number of minutes as `CALENDAR_SLOT_MINUTES` below;
   - the general availability: the weekdays of `CALENDAR_WEEKDAYS` and the hours of `CALENDAR_DAY_START` and
     `CALENDAR_DAY_END`, in the zone of `CALENDAR_TIME_ZONE` (Clio offers Monday to Friday at most, from tomorrow,
     for `CALENDAR_HORIZON_DAYS` days). No API exposes a booking page's availability, so these settings copy it by
     hand: change them whenever the page's weekdays or hours change, or Clio offers times the page does not;
   - "Checked calendars" (or "Check calendar availability"), so that other calendars' events block times on the page.
3. Open the schedule's booking page link and copy its URL: that is `CALENDAR_BOOKING_URL`.
4. In the new calendar's settings, "Integrate calendar", copy the "Calendar ID": that is `GOOGLE_CALENDAR_ID`.

A personal (free) Google account cannot put an appointment schedule on a secondary calendar, only on the primary
one. There, use the primary calendar: `GOOGLE_CALENDAR_ID` is the account's address, and every busy event on it
blocks Clio's slots.

**Time off.** To close the calls for a few days, put a busy event on that calendar: an "Out of office" event, or an
all-day event set to "Busy" (an all-day event is "Free" by default, and blocks nothing). It hides the times from the
booking page and from Clio alike, with no change to the settings.

Clio offers times from the free/busy of this calendar only. If an event elsewhere blocks a time, the booking page
hides it but Clio may still show it; the page is what confirms a booking, and Clio says so.

## 2. The Google Cloud project

1. In the Google Cloud console, create a project for Clio (or reuse one that holds nothing else).
2. In "APIs and services", "Library", enable **Google Calendar API** and **Calendar MCP API**. Both are needed: the
   Calendar API alone does not enable the MCP server.
3. In "Google Auth Platform", "Branding" and "Audience": an External app (a personal account cannot choose Internal),
   with Nestor's account as a test user. Set the publishing status to **In production** when the console allows it:
   while an External app is in Testing, Google expires its refresh tokens after a few days, and the calendar would go
   quiet until a new grant. If it stays in Testing, `check_calendar` (section 5) shows the failure when it happens.
4. In "Data access", add only the free/busy scope **`.../auth/calendar.freebusy`** ("View your availability in your
   calendars"). Nothing else: the grant can never hold more than the consent screen lists.

## 3. The OAuth client

In "Google Auth Platform", "Clients", "Create client":

- Application type: **Web application**.
- **Use this client for an AI-powered agent**: ticked. Google's Calendar MCP server refuses tokens from a client
  without it ("invalid token").
- Authorised redirect URI: `http://localhost:8765`. Nothing serves it; it only carries the code back in the browser's
  address bar.

Keep the client ID and the client secret: they are `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`, and the
secret goes in the password manager and the instance's `.env`, nowhere else.

## 4. The refresh token

Run `calendar_grant` locally, from the repository with its virtual environment, after putting
`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` and `GOOGLE_OAUTH_TOKEN_URL` in the local `.env`. It prints
the refresh token, so run it where the terminal is not recorded. An SSM session on the instance may be logged, and
the token would land in those logs; if it must run there, check the session's logging first and prefix each command
with `$COMPOSE exec api`, as in the [runbook](runbook.md).

1. Print the consent URL, giving Google's OAuth 2.0 authorization endpoint (from Google's "OAuth 2.0 for web server
   applications" guide):

   ```sh
   python manage.py calendar_grant --auth-url <authorization endpoint> --redirect-uri http://localhost:8765
   ```

2. Open the URL in a browser, sign in with the account that owns the booking calendar, and agree. The consent screen
   must ask for one thing only: to view your availability in your calendars. If it asks for more, stop.
3. The browser lands on `http://localhost:8765/?code=...&scope=...`, a page that does not load. Copy the value of
   `code` (up to the next `&`; percent-encoded or not, either works), then within a few minutes:

   ```sh
   python manage.py calendar_grant --code <code> --redirect-uri http://localhost:8765
   ```

   It prints the granted scopes and `GOOGLE_CALENDAR_REFRESH_TOKEN=...`. It refuses to print the token when the grant
   holds anything beyond free/busy, and says when Google sent no refresh token (Google sends one on the first consent
   only: revoke the grant, section 7, and start again).

The refresh token is a secret: into the instance's `.env` and the password manager, never a file, a ticket or a chat.

## 5. The instance's settings

In `/opt/portfolio-assistant/.env` (descriptions in `.env.example`):

| Setting | Value |
| --- | --- |
| `GOOGLE_CALENDAR_MCP_URL` | The Calendar MCP server's endpoint for clients without form elicitation (the "self mode" endpoint in Google's Calendar MCP reference) |
| `GOOGLE_OAUTH_TOKEN_URL` | Google's OAuth 2.0 token endpoint (same guide as the authorization endpoint) |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | From section 3 |
| `GOOGLE_CALENDAR_REFRESH_TOKEN` | From section 4 |
| `GOOGLE_CALENDAR_ID` | From section 1 |
| `CALENDAR_BOOKING_URL` | From section 1 |
| `CALENDAR_TIME_ZONE`, `CALENDAR_DAY_START`, `CALENDAR_DAY_END`, `CALENDAR_SLOT_MINUTES` | The booking page's zone, hours and duration (defaults: `Europe/Madrid`, `09:00`, `18:00`, `30`) |
| `CALENDAR_WEEKDAYS` | The booking page's weekdays, some of `mon,tue,wed,thu,fri` (default: all five) |
| `CALENDAR_HORIZON_DAYS`, `CALENDAR_SLOT_COUNT` | How many days ahead and how many slots Clio offers (defaults: `7`, `3`) |

Then recreate the `api` container, as for the kill switch in the [runbook](runbook.md): settings are read at startup.
A zone, hours or numbers that cannot work stop startup with a message naming the setting.

## 6. Checks

On the instance:

```sh
$COMPOSE exec api python manage.py check_calendar --try-write
```

It must print, in order:

1. `Scopes: ... (free/busy only)`. It fails when the token holds anything else, before reading or writing.
2. `Free periods from <date> for N days: <count>` and `Slots Clio would offer: <count>`. During working hours with an
   empty booking calendar, both are above zero. A failure names its kind: `omitted` means Google could not read the
   calendar with this grant (check `GOOGLE_CALENDAR_ID`, and that the account that granted owns the calendar).
3. `Write refused, as it should be`. It asks the server to create a one-minute event, a year ahead, on the booking
   calendar, and passes only when Google refuses. If it ever prints `THE WRITE SUCCEEDED`, revoke the grant now
   (section 7), delete the event "Clio write check" and start again from section 2, step 4.

Then ask Clio, on the site, as a visitor who meets the lead criteria, for a call: she shows the slots and the booking
page. The api's log lines `calendar_unavailable` name the kind of a failure only (`not_configured`, `broad_grant`,
`omitted`, `tool_error`, `bad_response`, `TimeoutError`, an HTTP error's class); the visitor still gets the booking page.

## 7. Revoking and rotating

- Revoke: Google Account, "Security", "Your connections to third-party apps and services", the Clio app, "Delete all
  connections". Then empty `GOOGLE_CALENDAR_REFRESH_TOKEN` and recreate `api`: Clio gives the booking page alone. The
  cached access token lives in Redis for under an hour; a call that Google refuses drops it at once.
- Rotate: revoke, then sections 4 to 6.
- Switch the slots off without touching Google: empty `GOOGLE_CALENDAR_ID` and recreate `api`.
