# collective.accountexpiry

Give a Plone user account an expiry date.
Your volunteers, students and guest editors keep access for as long as they need it, and no longer, without you having to remember to remove them.

- **Accounts stop working on their own.** From the day after the expiry date, the person can't log in. If they're already logged in, the site treats them as a visitor.
- **Nobody is caught out.** 14 days before, the person and your Managers and Site Administrators get an email. The person gets a second email the day before.
- **You hear when it happens.** Your Managers and Site Administrators get an email once an account has expired.
- **Nothing is lost.** Their pages, roles and groups stay. Give them a later date, or clear it, and they can log in again straight away.
- **Only you can change it.** People can't change their own expiry date, and only a Manager can change a Manager's.

This is the backend, for Plone 6.0, 6.1 and 6.2.
Install it with its Volto frontend, [`@plone-collective/volto-account-expiry`](https://www.npmjs.com/package/@plone-collective/volto-account-expiry), which shows a warning banner and the dates in the Users control panel.

## Install

1.  Add `collective.accountexpiry` to your backend's dependencies, and install it.
2.  In **Site Setup → Add-ons**, install **Account Expiry**.
    This adds an **Expiry date** field to the user schema, and a PAS plugin, `acl_users/user_expiry`, which keeps the dates.
3.  Have your server call `@@notify-expired-users` once a day, to send the emails:

    ```cron
    15 6 * * * plone curl --fail --silent --show-error --max-time 60 http://localhost:8080/Plone/@@notify-expired-users
    ```

    It only runs for a request from the server itself, or for a Manager.
    A job that calls from somewhere else sends a token instead: set `ACCOUNT_EXPIRY_NOTIFY_TOKEN` in the backend's environment, and send it in the `X-Account-Expiry-Token` header.

The [full documentation](https://github.com/collective/collective.accountexpiry#readme) covers setting dates, a systemd timer for the emails, and the frontend settings.

## Contribute

- [Issue tracker](https://github.com/collective/collective.accountexpiry/issues)
- [Source code](https://github.com/collective/collective.accountexpiry/)

## License

The project is licensed under GPLv2.
