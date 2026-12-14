"""Email about accounts that are about to expire, and that have expired.

Something on the server, such as a cron job or a systemd timer, calls
@@notify-expired-users once a day. It sends:

- the user a warning 14 days before their account expires, and another the
  day before;
- the Managers and Site Administrators a warning 14 days before;
- the Managers and Site Administrators an email once it has expired.

Each is sent once per expiry date: setting a new date starts them over. A
date set less than 14 days away gets its warnings on the next run, and one
set for tomorrow or today only gets the last one. An email that has nobody
to go to yet (the user has no address, or no admin has one) stays due, so it
goes out on the first run after an address is added.

The emails are in the site's language, and the user's own warnings in the
language of their profile when they have chosen one.
"""

from collective.accountexpiry import _
from collective.accountexpiry import PACKAGE_NAME
from collective.accountexpiry.expiry import is_expired
from collective.accountexpiry.expiry import parse_date
from collective.accountexpiry.expiry import PLUGIN_ID
from collective.accountexpiry.expiry import site_today
from collective.accountexpiry.expiry import WARN_DAYS
from plone import api
from plone.protect.interfaces import IDisableCSRFProtection
from Products.Five.browser import BrowserView
from urllib.parse import urlparse
from zExceptions import Unauthorized
from zope.component import queryUtility
from zope.i18n import translate
from zope.i18n.interfaces import ITranslationDomain
from zope.interface import alsoProvides

import hmac
import logging
import os


logger = logging.getLogger(__name__)

ADMIN_ROLES = {"Manager", "Site Administrator"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# Any of these means the request came through a proxy, so it isn't from the
# server itself, whatever its address.
FORWARDED_HEADERS = (
    "X-Forwarded-For",
    "X-Forwarded-Host",
    "X-Forwarded-Proto",
    "X-Real-IP",
    "Forwarded",
    "Via",
)
# When this is set in the environment, the daily job must send it in the
# TOKEN_HEADER, wherever it calls from.
TOKEN_ENV = "ACCOUNT_EXPIRY_NOTIFY_TOKEN"  # noqa: S105
TOKEN_HEADER = "X-Account-Expiry-Token"  # noqa: S105

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MONTHS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)


# Language


def catalog_language(domain, language):
    """The language to ask this domain for: 'pt-br' is kept as 'pt_BR'."""
    utility = queryUtility(ITranslationDomain, domain)
    if utility is None or not language:
        return "en"
    available = set(utility.getCatalogsInfo())
    base, _sep, region = language.replace("-", "_").partition("_")
    candidates = [f"{base.lower()}_{region.upper()}"] if region else []
    candidates.append(base.lower())
    for candidate in candidates:
        if candidate in available:
            return candidate
    return "en"


def site_language():
    return api.portal.get_registry_record("plone.default_language", default="") or "en"


def language_of(user):
    """The language of the user's profile, or the site's."""
    return (user.getProperty("language", "") or "").strip() or site_language()


def tr(message, language):
    return translate(message, target_language=catalog_language(PACKAGE_NAME, language))


def name_of(kind, key, english, language):
    """A weekday or month name, from Plone's own translations."""
    msgid = f"{kind}_{key}"
    name = translate(
        msgid,
        domain="plonelocales",
        target_language=catalog_language("plonelocales", language),
        default=english,
    )
    return english if name == msgid else name


def short_date(day, language="en"):
    month = name_of("month", MONTHS[day.month - 1], f"{day:%B}", language)
    return f"{day.day} {month} {day.year}"


def long_date(day, language="en"):
    weekday = name_of("weekday", WEEKDAYS[day.weekday()], f"{day:%A}", language)
    return f"{weekday} {short_date(day, language)}"


# Who and where


def admin_addresses():
    """{user id: email} of the Managers and Site Administrators who can log in.

    This walks every user, so a run works it out once.
    """
    plugin = api.portal.get().acl_users[PLUGIN_ID]
    addresses = {}
    for user in api.user.get_users():
        user_id = user.getId()
        if is_expired(plugin.get_expiry(user_id)):
            continue
        if not ADMIN_ROLES & set(api.user.get_roles(user=user)):
            continue
        email = (user.getProperty("email") or "").strip()
        if email:
            addresses[user_id] = email
    return addresses


def admin_emails(exclude=(), admins=None):
    """Email addresses of the Managers and Site Administrators who can log in."""
    if admins is None:
        admins = admin_addresses()
    return sorted({
        email for user_id, email in admins.items() if user_id not in exclude
    })


def is_local_url(url):
    """Whether an address is this machine's own, or isn't an address at all."""
    host = urlparse(url if "//" in url else f"//{url}").hostname or ""
    return not host or host in LOCAL_HOSTS or host.endswith(".localhost")


def users_url():
    """Where an admin changes the dates, or '' when the site's address isn't known.

    The daily job calls the site as localhost, so the request can't tell us
    the public address: a link made from it would be no use in an email.
    """
    portal_url = api.portal.get().absolute_url()
    frontend = api.portal.get_registry_record("volto.frontend_domain", default=None)
    if frontend is None:
        # No plone.volto: a Classic UI site.
        base, path = portal_url, "/@@usergroup-userprefs"
    else:
        base, path = frontend.strip(), "/controlpanel/users"
        if not base or is_local_url(base):
            base = portal_url
    if is_local_url(base):
        return ""
    return base.rstrip("/") + path


def site_name():
    """The site's title, as people know it, for the emails."""
    title = api.portal.get_registry_record("plone.site_title", default="")
    return title or api.portal.get().Title() or "the website"


# The emails


def details_of(user, language):
    fullname = user.getProperty("fullname") or user.getUserName()
    email = (user.getProperty("email") or "").strip()
    return {
        "fullname": fullname,
        "username": user.getUserName(),
        "email": email or tr(_("mail_no_email", default="no email address"), language),
        "site": site_name(),
    }


def where_to_change(language, extend):
    """The last paragraph of an email to the admins."""
    url = users_url()
    if extend:
        with_link = _(
            "mail_extend_link",
            default=(
                "To give them longer, change or clear their expiry date in the "
                "Users control panel:\n${url}"
            ),
            mapping={"url": url},
        )
        without_link = _(
            "mail_extend",
            default=(
                "To give them longer, change or clear their expiry date in the "
                "Users control panel."
            ),
        )
    else:
        with_link = _(
            "mail_reopen_link",
            default=(
                "To let them log in again, change or clear their expiry date in "
                "the Users control panel:\n${url}"
            ),
            mapping={"url": url},
        )
        without_link = _(
            "mail_reopen",
            default=(
                "To let them log in again, change or clear their expiry date in "
                "the Users control panel."
            ),
        )
    return tr(with_link if url else without_link, language)


def message_for(user, expiry, language=None):
    """The email to the admins once an account has expired."""
    language = language or site_language()
    mapping = details_of(user, language)
    mapping["date"] = long_date(parse_date(expiry), language)
    subject = _(
        "mail_expired_subject",
        default="${fullname}'s account on ${site} has expired",
        mapping=mapping,
    )
    body = _(
        "mail_expired_body",
        default=(
            "The account for ${fullname} (${username}, ${email}) on ${site} "
            "expired at the end of ${date}. They can no longer log in."
        ),
        mapping=mapping,
    )
    text = f"{tr(body, language)}\n\n{where_to_change(language, extend=False)}\n"
    return tr(subject, language), text


def user_warning_for(user, expiry, days_left, language=None):
    """The email to the user before their account expires."""
    language = language or language_of(user)
    day = parse_date(expiry)
    mapping = details_of(user, language)
    mapping["date"] = long_date(day, language)
    mapping["days"] = str(days_left)
    subject = _(
        "mail_user_warning_subject",
        default="Your account on ${site} expires on ${date}",
        mapping={**mapping, "date": short_date(day, language)},
    )
    if days_left > 1:
        when = _(
            "mail_user_warning_days",
            default=(
                "Your account (${username}) on ${site} will expire at the end "
                "of ${date}, in ${days} days. After that you won't be able to "
                "log in."
            ),
            mapping=mapping,
        )
    elif days_left == 1:
        when = _(
            "mail_user_warning_tomorrow",
            default=(
                "Your account (${username}) on ${site} will expire at the end "
                "of tomorrow, ${date}. After that you won't be able to log in."
            ),
            mapping=mapping,
        )
    else:
        when = _(
            "mail_user_warning_today",
            default=(
                "Your account (${username}) on ${site} will expire at the end "
                "of today, ${date}. After that you won't be able to log in."
            ),
            mapping=mapping,
        )
    hello = _("mail_hello", default="Hello ${fullname},", mapping=mapping)
    ask = _(
        "mail_user_warning_ask",
        default=(
            "If you need it for longer, reply to this email and the site "
            "administrators can extend it."
        ),
    )
    text = f"{tr(hello, language)}\n\n{tr(when, language)}\n\n{tr(ask, language)}\n"
    return tr(subject, language), text


def admin_warning_for(user, expiry, days_left, language=None):
    """The email to the admins before an account expires."""
    language = language or site_language()
    day = parse_date(expiry)
    has_email = bool((user.getProperty("email") or "").strip())
    mapping = details_of(user, language)
    mapping["date"] = long_date(day, language)
    mapping["days"] = str(days_left)
    subject = _(
        "mail_admin_warning_subject",
        default="${fullname}'s account on ${site} expires on ${date}",
        mapping={**mapping, "date": short_date(day, language)},
    )
    if days_left > 1:
        when = _(
            "mail_admin_warning_days",
            default=(
                "The account for ${fullname} (${username}, ${email}) on ${site} "
                "will expire at the end of ${date}, in ${days} days."
            ),
            mapping=mapping,
        )
    elif days_left == 1:
        when = _(
            "mail_admin_warning_tomorrow",
            default=(
                "The account for ${fullname} (${username}, ${email}) on ${site} "
                "will expire at the end of ${date}, tomorrow."
            ),
            mapping=mapping,
        )
    else:
        when = _(
            "mail_admin_warning_today",
            default=(
                "The account for ${fullname} (${username}, ${email}) on ${site} "
                "will expire at the end of ${date}, today."
            ),
            mapping=mapping,
        )
    if has_email:
        told = _("mail_admin_told", default="They are being emailed about it too.")
    else:
        told = _(
            "mail_admin_not_told",
            default="They have no email address, so they haven't been told.",
        )
    text = (
        f"{tr(when, language)} {tr(told, language)}\n\n"
        f"{where_to_change(language, extend=True)}\n"
    )
    return tr(subject, language), text


def warnings_due(days_left):
    """The kinds of warning due with this many days left, earliest first."""
    if days_left < 0 or days_left > WARN_DAYS:
        return []
    if days_left <= 1:
        return ["admin", "user-last"]
    return ["admin", "user-first"]


def warn_expiring_users(admins=None):
    """Send the warnings that are due. Returns (user id, kind) for each sent."""
    plugin = api.portal.get().acl_users[PLUGIN_ID]
    today = site_today()
    sent = []
    for user_id, expiry in plugin.expiries():
        try:
            days_left = (parse_date(expiry) - today).days
        except (TypeError, ValueError):
            continue
        due = [
            kind
            for kind in warnings_due(days_left)
            if not plugin.was_warned(user_id, kind)
        ]
        if not due:
            continue
        user = api.user.get(userid=user_id)
        if user is None:
            continue
        for kind in due:
            if kind == "admin":
                if admins is None:
                    admins = admin_addresses()
                recipients = admin_emails(exclude={user_id}, admins=admins)
                subject, body = admin_warning_for(user, expiry, days_left)
            else:
                email = (user.getProperty("email") or "").strip()
                recipients = [email] if email else []
                subject, body = user_warning_for(user, expiry, days_left)
            if not recipients:
                # Still due: it goes out once there's an address to send to.
                continue
            for recipient in recipients:
                api.portal.send_email(recipient=recipient, subject=subject, body=body)
            plugin.mark_warned(user_id, kind)
            sent.append((user_id, kind))
            logger.info(
                "Warned %d people (%s) that %s's account expires on %s",
                len(recipients),
                kind,
                user_id,
                expiry,
            )
    return sent


def notify_expired_users(admins=None):
    """Send the emails that are due. Returns the user ids that were emailed."""
    plugin = api.portal.get().acl_users[PLUGIN_ID]
    today = site_today()
    sent = []
    for user_id, expiry in plugin.expiries():
        if not is_expired(expiry, today) or plugin.was_notified(user_id):
            continue
        user = api.user.get(userid=user_id)
        if user is None:
            continue
        if admins is None:
            admins = admin_addresses()
        recipients = admin_emails(exclude={user_id}, admins=admins)
        if not recipients:
            logger.warning("No one to tell that %s's account expired", user_id)
            continue
        subject, body = message_for(user, expiry)
        for recipient in recipients:
            api.portal.send_email(recipient=recipient, subject=subject, body=body)
        plugin.mark_notified(user_id)
        sent.append(user_id)
        logger.info(
            "Told %d admins that %s's account expired", len(recipients), user_id
        )
    return sent


# The view


def is_local_request(request):
    """A request made on the server itself, not passed on by a proxy.

    A proxy on the same machine also connects from 127.0.0.1, so the address
    alone isn't enough. The request must also carry none of the headers a
    proxy adds, and must have asked for the site as localhost, with no
    virtual hosting: a proxied request is for the site's public address.
    """
    if any(request.getHeader(name) for name in FORWARDED_HEADERS):
        return False
    if request.get("REMOTE_ADDR") not in LOCAL_HOSTS:
        return False
    if request.get("VirtualRootPhysicalPath") is not None:
        return False
    return is_local_url(request.get("SERVER_URL") or "")


def notify_token():
    return os.environ.get(TOKEN_ENV, "").strip()


def has_notify_token(request):
    expected = notify_token()
    given = (request.getHeader(TOKEN_HEADER) or "").strip()
    if not expected or not given:
        return False
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def may_run(context, request):
    """A Manager, or the daily job.

    With a token set on the server, the job must send it. Without one, the
    job must call from the server itself.
    """
    if api.user.has_permission("Manage portal", obj=context):
        return True
    if notify_token():
        return has_notify_token(request)
    return is_local_request(request)


class NotifyExpiredUsers(BrowserView):
    """For the daily timer on the server, or a Manager."""

    def __call__(self):
        if not may_run(self.context, self.request):
            raise Unauthorized("Only the server or a Manager can run this.")
        alsoProvides(self.request, IDisableCSRFProtection)
        with api.env.adopt_roles(["Manager"]):
            admins = admin_addresses() if self.has_work() else {}
            warned = warn_expiring_users(admins=admins)
            sent = notify_expired_users(admins=admins)
        self.request.response.setHeader("Content-Type", "text/plain; charset=utf-8")
        return (
            f"Sent {len(warned)} warning(s) about accounts expiring soon.\n"
            f"Emailed about {len(sent)} expired account(s).\n"
        )

    def has_work(self):
        return self.context.acl_users[PLUGIN_ID].has_dates()
