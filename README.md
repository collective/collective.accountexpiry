# Account Expiry

[![CI](https://github.com/collective/collective.accountexpiry/actions/workflows/main.yml/badge.svg)](https://github.com/collective/collective.accountexpiry/actions/workflows/main.yml)
[![PyPI](https://img.shields.io/pypi/v/collective.accountexpiry)](https://pypi.org/project/collective.accountexpiry/)
[![npm](https://img.shields.io/npm/v/@plone-collective/volto-account-expiry)](https://www.npmjs.com/package/@plone-collective/volto-account-expiry)

Give a Plone user account an expiry date.
Your volunteers, students and guest editors keep access for as long as they need it, and no longer, without you having to remember to remove them.

- **Accounts stop working on their own.** From the day after the expiry date, the person can't log in. If they're already logged in, the site treats them as a visitor.
- **Nobody is caught out.** 14 days before, the person and your Managers and Site Administrators get an email, so you can give them longer if they need it. The person gets a second email the day before.
- **A banner reminds them.** Whenever they're logged in during those 14 days, a banner on every page says when their account expires.
- **You hear when it happens.** Your Managers and Site Administrators get an email once an account has expired.
- **Nothing is lost.** Their pages, roles and groups stay. Give them a later date, or clear it, and they can log in again straight away.
- **Only you can change it.** People can't change their own expiry date, and it isn't on their personal information form.

It works with Plone 6.0, 6.1 and 6.2, and Volto 18, and comes in two parts that you install together:

| Part | Package | What it does |
| --- | --- | --- |
| Backend | [`collective.accountexpiry`](./backend/) on PyPI | Keeps the dates, stops expired accounts logging in, and sends the emails |
| Frontend | [`@plone-collective/volto-account-expiry`](./frontend/) on npm | Shows the banner, and the dates in the Users control panel |

## Install

### Backend

1.  Add `collective.accountexpiry` to your backend's dependencies, for example in `pyproject.toml`, and install it.
2.  In **Site Setup → Add-ons**, install **Account Expiry**.
    This adds:
    - an **Expiry date** field to the user schema;
    - a PAS plugin, `acl_users/user_expiry`, which keeps the dates.

    Uninstalling removes both, with the dates.

### Frontend

1.  Add `@plone-collective/volto-account-expiry` to your frontend's `package.json`.

    ```json
    "dependencies": {
        "@plone-collective/volto-account-expiry": "*"
    }
    ```

2.  Add it to the add-ons in your `volto.config.js`.

    ```javascript
    const addons = ['@plone-collective/volto-account-expiry'];
    ```

### The daily emails

The emails are sent by the `@@notify-expired-users` view.
Something on your server must call it once a day, such as a cron job or a systemd timer.
It only runs for a Manager, or for a request from the server itself: one made to `localhost`, with no virtual hosting, and none of the headers a proxy adds (`X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Real-IP`, `Forwarded`, `Via`).

If your job can't call the site that way, for example from another container, give it a token instead.
Set `ACCOUNT_EXPIRY_NOTIFY_TOKEN` in the backend's environment to a long random string, and have the job send it in the `X-Account-Expiry-Token` header:

```shell
curl --fail --silent --show-error --max-time 60 -H "X-Account-Expiry-Token: $ACCOUNT_EXPIRY_NOTIFY_TOKEN" http://backend:8080/Plone/@@notify-expired-users
```

Once a token is set, every call that isn't from a Manager needs it, even one from the server itself.

With cron, changing `Plone` to your site's id:

```cron
# /etc/cron.d/account-expiry
15 6 * * * plone curl --fail --silent --show-error --max-time 60 http://localhost:8080/Plone/@@notify-expired-users
```

Or with a systemd timer:

```ini
# /etc/systemd/system/account-expiry.service
[Unit]
Description=Email about expiring and expired Plone accounts

[Service]
Type=oneshot
User=plone
ExecStart=/usr/bin/curl --fail --silent --show-error --max-time 60 http://localhost:8080/Plone/@@notify-expired-users
```

```ini
# /etc/systemd/system/account-expiry.timer
[Unit]
Description=Daily email about expiring and expired Plone accounts

[Timer]
OnCalendar=*-*-* 06:15:00
Persistent=true

[Install]
WantedBy=timers.target
```

```shell
sudo systemctl daemon-reload
sudo systemctl enable --now account-expiry.timer
```

- The view replies with how many emails it sent.
- Each email is sent once per expiry date, so running it more often does no harm.
- To send any that are due straight away, a Manager can open `https://your.site/++api++/@@notify-expired-users`.
- The emails come from the site's email address, with Plone's mail settings, and name the site by its title.
- They are in the site's language (English, German, Italian, Portuguese (Brazil) or Spanish), and a person's own warnings are in the language of their profile if they chose one.
- The emails to Managers and Site Administrators link to the Users control panel when the site's public address is known: from **Site Setup → Volto → Frontend domain** with Volto, or from the address the job calls with Classic UI. A job that calls `localhost` on a Classic UI site sends them without the link.
- Managers and Site Administrators get them only if they have an email address and their own account hasn't expired.

## Use

### Set or change a date

1. Go to **Site Setup → Users**.
2. In the user's row, open the **…** menu and choose **Edit**.
3. Set **Expiry date**, and save.

The date then shows under the user's name.
Once it has passed, it says "Expired" in red.
You can also set it when you add a user.

### Let someone log in again

Change their expiry date to a later day, or clear it, and save.
If you give them a new date, the warnings start over for that date.

### Good to know

- The person can log in until the end of their expiry date, in the site's time zone (**Site Setup → Date and Time**).
- If you set a date less than 14 days away, the first warnings go out on the next daily run.
  For a date of today or tomorrow, the person gets only the last warning.
- If the person has no email address, only the Managers and Site Administrators are warned.
  If you give them an address later, their warning goes out on the next daily run.
- Only a Manager can change a Manager's expiry date, and one Manager must always have no expiry date, so the site can't lock everyone out.
- With Classic UI, set the date in **Site Setup → Users**, on the user's **Personal Information** tab. It isn't on people's own form.
- The person can close the banner, and it comes back once on the day before.

## Settings

### Time zone

The banner and the Users control panel count days in each visitor's own time zone.
To count them in the site's time zone, as the backend does, set it in your frontend's configuration:

```javascript
config.settings.accountExpiry = {
  timeZone: 'America/Chicago',
};
```

### Where the banner goes

The banner is in Volto's `aboveContent` slot, which every Volto site has.
To move it, for example to the top of the page with Volto Light Theme's `aboveHeader` slot:

```javascript
import ExpiryBanner from '@plone-collective/volto-account-expiry/components/ExpiryBanner';

config.unRegisterSlotComponent('aboveContent', 'AccountExpiryBanner', 0);
config.registerSlotComponent({
  slot: 'aboveHeader',
  name: 'AccountExpiryBanner',
  component: ExpiryBanner,
});
```

### Colours

The banner is yellow, and red on the last day.
To match your theme, set any of these CSS custom properties:

```css
:root {
  --account-expiry-background: #f2efec;
  --account-expiry-foreground: #5f211f;
  --account-expiry-border: #762b29;
  --account-expiry-last-background: #762b29;
  --account-expiry-last-foreground: #fff;
  --account-expiry-last-border: #5f211f;
  --account-expiry-muted: #555; /* the date in the Users control panel */
  --account-expiry-expired: #b0001a; /* "Expired" in the Users control panel */
}
```

## How it works

- **The dates** are kept by the `user_expiry` PAS plugin, as the `expiry_date` user property.
  The plugin is first in the authentication and properties plugin lists.
  It refuses a change to the date from anyone without the **Plone Site Setup: Users and Groups** permission, and the add-on's `@userschema` leaves the field out for them.
- **Logging in:** for an expired account, the plugin blanks the password, the Volto token or the classic session cookie before the other plugins check them, so the request is anonymous.
  If your site has another way of signing in that the plugin can't read, such as single sign-on from a request header, the add-on checks again once Plone knows who the request is from, and refuses it (403) for an expired account.
- **The banner** reads the logged-in user's own `expiry_date` from `@users/<id>`, and remembers in the browser's local storage that they closed it.

## Develop

You need [uv](https://docs.astral.sh/uv/), Node.js 22 with pnpm, and Make.

```shell
git clone https://github.com/collective/collective.accountexpiry.git
cd collective.accountexpiry
make install
make backend-create-site
make backend-start     # http://localhost:8080/
make frontend-start    # in another shell: http://localhost:3000/
```

| Command | What it does |
| --- | --- |
| `make check` | Runs the linters on both parts |
| `make format` | Formats both parts |
| `make test` | Runs the backend and frontend tests |

Each change needs a news entry in `backend/news/` or `frontend/packages/volto-account-expiry/news/`; see [towncrier](https://towncrier.readthedocs.io/).

## Contribute

- [Issue tracker](https://github.com/collective/collective.accountexpiry/issues)
- [Source code](https://github.com/collective/collective.accountexpiry/)

## License

The backend is licensed under GPLv2, and the frontend under the MIT license.

## Credits

Written for the [International Medieval Sermon Studies Society](https://new.imsss.net/).
Generated with [Cookieplone](https://github.com/plone/cookieplone).
