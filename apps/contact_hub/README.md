# Contact Hub for Frappe v16

Self-hosted contact conversations with a Vue inbox, SIP.js softphone, configurable
SMS adapters, native Frappe email, visitor chat, agent activity, and audit records.
The app is separate from Frappe core and uses MariaDB through Frappe DocTypes.

## What is implemented

- Contact form conversation panel and a unified Desk page at `/desk/communications`.
- The Contact page itself has contact details beside the conversation on desktop;
  on smaller screens the conversation appears first. Its Conversations button
  focuses the embedded composer without navigating away from the contact.
- SMS, email, chat, note, and call history linked to each contact.
- Browser SIP registration, incoming calls, outgoing calls, dial pad, DTMF,
  mute, hangup, and a phone panel that survives Desk navigation.
- Individual encrypted SIP credentials per agent; configurable PBX domain/WSS URL.
- Queued outbound SMS with Semaphore and Generic JSON adapters, idempotent submit,
  safe handling of ambiguous dispatch, and Semaphore status polling.
- Native Email Account / Email Queue integration and incoming email linking when
  the sender matches exactly one contact. Replies to linked emails use Frappe's
  normal message threading. HTML email is shown as text in this inbox.
- Self-hosted website chat at `/contact-chat`. Agents receive document-scoped
  realtime updates; visitors poll their own session every four seconds.
- Signed, timestamped, replay-protected provider events for PBX calls, inbound SMS,
  message status, and authorized recordings.
- Explicit recording authorization, restricted AMI recording actions over verified
  TLS, private WAV storage, restricted playback, and access audits.
- Agent presence and today's call/message totals for communications managers.

## What still needs external setup

The app does not include a running FreePBX server, a SIP trunk, a Semaphore
account, Gmail credentials, or a two-way SMS number. Calls and external messages
cannot be tested end to end until these are connected. No paid API or license is
required by this app. Carrier/SMS charges, hosting, and mailbox limits still apply.

Browser call states are marked **Agent reported** until the signed PBX bridge
confirms them. Recording controls require an active server-confirmed channel.
Semaphore's `Sent` status means delivery to the network, so the app displays
**Sent to network**, not delivery to the recipient's handset.

## Install from this monorepo

Use an existing Frappe v16 bench with Python 3.14 and Node 24. From the bench:

```bash
cp -a /absolute/path/to/frappe_bench_repo/apps/contact_hub apps/
./env/bin/python -m pip install -e apps/contact_hub
# Add contact_hub as its own line in sites/apps.txt, if it is not already there.
cd apps/contact_hub
npm ci --ignore-scripts
npm run build
cd ../..
bench --site your-site install-app contact_hub
bench build --app contact_hub
bench --site your-site clear-cache
```

Restart the web server and workers after installation. `npm run build` bundles
Vue and SIP.js locally; no frontend CDN is used. `npm ci --ignore-scripts` is safe
for the pinned build dependencies here; esbuild includes the platform binary as
an optional package. `package-lock.json` pins dependency resolution.

## Roles

- **Communications Agent:** contact conversations, own extension, calling, sending,
  notes, and chat replies. Frappe Contact read/write permissions still apply.
- **Communications Manager:** provider settings, agent activity, and audit records.
- **Recording Supervisor:** recording playback, in addition to a communications
  role and permission to the linked Contact. Managers can also play recordings.
- **System Manager:** administration.

Contact Hub grants its agent/manager roles Contact read/write/create/email access.
Use Frappe User Permissions to restrict which contacts an employee may access.
It does not grant employee access to HR, payroll, or other unrelated records.
Audit rows are append-only through the app and normal document APIs; a database
administrator can still change underlying database records.

## Configure email

1. Open **CH Settings**, then the configured **Email Account**.
2. Choose your email service and enter its connection settings in that account.
3. For Gmail, use OAuth or a Google app password if your account supports one;
   never use a normal Google account password. Enter credentials in Frappe's
   Password field, which is encrypted by the site.
4. For SMTP, Gmail normally uses `smtp.gmail.com`, port `587`, with TLS. For
   incoming replies use IMAP at `imap.gmail.com`, port `993`, with SSL.
5. Enable outgoing and incoming after credential validation. Choose
   **Communication** for the incoming IMAP folder's Append To and enable normal
   email linking. Ensure the bench scheduler and workers are running.
6. Select that Email Account in **CH Settings**. The app does not override other
   site email accounts or store mailbox credentials in source files.

Google app passwords require 2-Step Verification and are unavailable on some
accounts: <https://support.google.com/mail/answer/185833>.

## Configure SIP / FreePBX

1. Run FreePBX/Asterisk on a suitable Linux host or VM. This app does not install
   or modify FreePBX's generated configuration.
2. Create a PJSIP extension for each agent with WebRTC enabled, a trusted WSS
   certificate, audio codecs supported by the browser, ICE, DTLS-SRTP, and working
   media routing. Configure STUN/TURN when required. The Settings form has STUN
   and TURN URLs; each agent's profile holds their encrypted TURN credential.
   No third-party STUN server is used by default.
3. Enter the SIP domain and WSS URL in **CH Settings**, then enable browser calling.
4. Each agent creates **CH Agent**, selects their own Frappe user, and enters their
   extension, authentication username, and SIP password.
5. Open the dial pad and connect the extension. Use HTTPS for Frappe (localhost
   development is also supported), trust the PBX certificate, and allow the
   microphone when prompted by the browser.
6. Test between two internal extensions first. Philippine mobile calls need a
   selected trunk, DID for incoming calls, appropriate outbound/inbound routes,
   and a dial plan that accepts/normalizes `+63` numbers.

PBX domain, WSS endpoint, extension credentials, sender name, gateway URLs, and
provider keys are configured in Frappe, not embedded in the client bundle.

## PBX events and recording

The browser handles SIP/media. A separate signed bridge supplies authoritative
call state and channel IDs. `tools/asterisk_bridge.py` listens for explicit AMI
UserEvents and keeps a durable local outbox while Frappe is unavailable.

Install it on the PBX host. Set the following in a protected environment file:

```text
CH_SITE_URL=https://your-frappe-host
CH_WEBHOOK_SECRET=<the secret configured in CH Settings>
CH_SPOOL_DIR=/var/lib/contact-hub/events
CH_RECORDINGS_DIR=/var/spool/asterisk/monitor
AMI_HOST=<your-pbx-host>
AMI_PORT=<your-TLS-AMI-port>
AMI_USERNAME=<restricted-event-reader>
AMI_PASSWORD=<its-password>
AMI_CA_FILE=<optional-CA-certificate-path>
```

Keep the file readable only by the bridge service user. A sample systemd unit is
provided. Use a restricted AMI event reader and configured event filters.

Add events to your **custom** FreePBX/Asterisk dialplan hooks, preserving generated
configuration. The event contract is:

```text
UserEvent: ContactHubCall
CallID: <original browser SIP Call-ID>
Extension: <agent extension>
Number: <remote number in E.164, or internal extension>
Direction: Inbound | Outbound
State: ringing | answered | completed | missed | busy | failed | canceled
Channel: <agent channel, such as PJSIP/1001-00000001>
Timestamp: <site-local YYYY-MM-DD HH:MM:SS, optional>
```

Correlate events using the browser's SIP Call-ID, not just Asterisk's Linkedid.
The bridge does not guess trunk routing, channel ownership, or FreePBX hooks.
Your PBX integration must emit the appropriate events for its dialplan. An inbound
call may be logged before the browser creates its own record; verify correlation
when commissioning the PBX bridge.

For recording, enable the setting, configure a separate restricted TLS AMI account
capable of `MixMonitor` / `StopMixMonitor`, and grant agent recording only if wanted.
The user must explicitly confirm recording authorization. No shell command is
included in AMI actions. Output is `contact-hub-<interaction-id>.wav`.

After the recorder closes the file, emit `UserEvent: ContactHubRecording` with
`Interaction: <Frappe interaction ID>` and `File: <absolute WAV path>`. The bridge
restricts file access to its recording directory. The upload limit is 20 MiB per
WAV. The receiving app rejects calls without recorded authorization and saves
files privately; it does not publish public recording URLs.

## SMS adapters and inbound events

For Semaphore choose **Semaphore**, enter your API URL, encrypted API key, and
registered sender name. The adapter follows <https://www.semaphore.co/docs>.
No test SMS is sent during installation. Inbound SMS is disabled for this adapter.

**Generic JSON** sends:

```json
{"to":"+63...","message":"...","sender":"...","client_reference":"..."}
```

The configured gateway must return `{"id":"...","status":"accepted"}`,
`queued`, or `delivered`. Authentication is Bearer, Basic, or None, configured
in settings. Other provider protocols can be implemented as adapter subclasses.
Installed Frappe apps can register them through the `contact_hub_sms_providers`
hook as `{ "Provider name": "my_app.sms.ProviderClass" }`.

For a two-way gateway, enable inbound events and forward normalized provider
events to `/api/method/contact_hub.events.receive`. A small provider-specific relay
may be needed to verify its native signatures and produce this app's contract.

Every event uses a unique `id`. Set `X-CH-Timestamp` to Unix seconds and
`X-CH-Signature` to hex HMAC-SHA256 of `timestamp + '.' + raw_json_body`, with
the configured signing secret. Timestamps older/newer than five minutes and
changed event-ID replays are rejected. Delivery retries must preserve the body.

Inbound SMS: `{"id":"...","kind":"sms","from":"+63...","text":"...","message_id":"..."}`.
Status: `{"id":"...","kind":"sms_status","message_id":"...","status":"Delivered"}`.

## Website chat and contact identity

Enable visitor chat in **CH Settings** and open `/contact-chat`. Each session has
a random bearer token, expires after seven days, and can read only its own chat
messages. The endpoint cannot return email, notes, recordings, or another session.
Sessions are rate limited and messages are rendered as text.

A visitor-provided email is unverified, so a new session creates a separate contact
instead of attaching to an existing client's history. Verify identity before
merging guest contacts using Frappe's normal Contact tools. Publishing an embedded
widget on a different website additionally requires appropriate framing/origin
configuration; no public tunnel or external exposure is enabled by installation.

## Checks

On an isolated installed site named `test_*`:

```bash
bench --site test_contact_hub execute contact_hub.tests.run_checks
```

Tests mock external sends and AMI actions. They cover permissions, own-extension
secrets, signed/replayed events, SMS acceptance, idempotency, guest session
isolation, private recordings, and recording authorization. These checks do not
replace live PBX, gateway, Gmail, and handset acceptance tests.
