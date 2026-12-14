"""The PAS plugin that keeps account expiry dates and enforces them.

It plays three parts:

- **Properties:** it keeps each user's expiry date and serves it as the
  ``expiry_date`` member property. It comes first among the properties
  plugins, so its value is the one people see. A change to the date from
  someone who can't manage users is refused, so people can't change or clear
  their own (plone.restapi lets users set any property on themselves). Only a
  Manager can change a Manager's date, and the last Manager without a date
  can't be given one, so nobody is locked out of the site by it.
- **Authentication:** it comes first among the authentication plugins. It
  never authenticates anyone itself. When the credentials belong to an expired
  account, it blanks them, so the plugins after it refuse them and the request
  is anonymous. That covers a login and password (Volto's @login, the classic
  login form, HTTP basic auth), a Volto token, and a classic session cookie
  that the user got before their account expired. Any other way of signing in
  is caught after traversal (see enforce.py).
- **Notifications:** it remembers which expiry dates it has already emailed
  about, and which warnings it has sent before each one, so each is sent
  once.
"""

from AccessControl import ClassSecurityInfo
from AccessControl import getSecurityManager
from AccessControl import Unauthorized
from AccessControl.class_init import InitializeClass
from BTrees.OOBTree import OOBTree
from collective.accountexpiry.expiry import FIELD
from collective.accountexpiry.expiry import is_expired
from collective.accountexpiry.expiry import normalize
from collective.accountexpiry.expiry import PLUGIN_ID
from plone.session import tktauth
from Products.PlonePAS.interfaces.plugins import IMutablePropertiesPlugin
from Products.PlonePAS.sheet import MutablePropertySheet
from Products.PluggableAuthService.interfaces.plugins import IAuthenticationPlugin
from Products.PluggableAuthService.interfaces.plugins import IPropertiesPlugin
from Products.PluggableAuthService.plugins.BasePlugin import BasePlugin
from zExceptions import Forbidden
from zope.interface import implementer

import base64
import json
import logging


logger = logging.getLogger(__name__)

MANAGE_USERS = "Plone Site Setup: Users and Groups"
MANAGE_PORTAL = "Manage portal"


@implementer(
    IAuthenticationPlugin,
    IMutablePropertiesPlugin,
    IPropertiesPlugin,
)
class UserExpiryPlugin(BasePlugin):
    """Keeps and enforces account expiry dates."""

    meta_type = "Account Expiry"
    security = ClassSecurityInfo()

    def __init__(self, plugin_id=PLUGIN_ID, title="Account expiry dates"):
        self._setId(plugin_id)
        self.title = title
        self._expiry = OOBTree()
        self._notified = OOBTree()
        self._warned = OOBTree()

    # Expiry dates

    @security.private
    def has_dates(self):
        """Whether any account has an expiry date at all."""
        return bool(len(self._expiry))

    @security.private
    def get_expiry(self, user_id):
        return self._expiry.get(user_id, "")

    @security.private
    def set_expiry(self, user_id, value):
        """Set a user's expiry date, with no permission check."""
        value = normalize(value)
        if value == self.get_expiry(user_id):
            return
        if value:
            self._expiry[user_id] = value
        elif user_id in self._expiry:
            del self._expiry[user_id]
        for storage in (self._notified, self._warned):
            if user_id in storage:
                del storage[user_id]

    @security.private
    def expiries(self):
        """(user_id, expiry date) for every user who has one."""
        return list(self._expiry.items())

    @security.private
    def was_notified(self, user_id):
        expiry = self.get_expiry(user_id)
        return bool(expiry) and self._notified.get(user_id) == expiry

    @security.private
    def mark_notified(self, user_id):
        self._notified[user_id] = self.get_expiry(user_id)

    @security.private
    def was_warned(self, user_id, kind):
        """Whether this kind of warning went out for the current expiry date."""
        expiry = self.get_expiry(user_id)
        sent_for, kinds = self._warned.get(user_id, ("", ()))
        return bool(expiry) and sent_for == expiry and kind in kinds

    @security.private
    def mark_warned(self, user_id, kind):
        expiry = self.get_expiry(user_id)
        sent_for, kinds = self._warned.get(user_id, ("", ()))
        if sent_for != expiry:
            kinds = ()
        if kind not in kinds:
            self._warned[user_id] = (expiry, (*kinds, kind))

    # IPropertiesPlugin

    @security.private
    def getPropertiesForUser(self, user, request=None):
        if getattr(user, "isGroup", lambda: False)():
            return None
        return MutablePropertySheet(
            self.getId(),
            schema=[(FIELD, "string")],
            **{FIELD: self.get_expiry(user.getId())},
        )

    # IMutablePropertiesPlugin

    @security.private
    def setPropertiesForUser(self, user, propertysheet):
        user_id = user.getId()
        value = normalize(propertysheet.getProperty(FIELD, ""))
        if value == self.get_expiry(user_id):
            return
        portal = self._getPAS().aq_parent
        security_manager = getSecurityManager()
        if not security_manager.checkPermission(MANAGE_USERS, portal):
            raise Unauthorized("You can't change when an account expires.")
        if "Manager" in user.getRoles():
            # As with a Manager's password and email address, which Site
            # Administrators can't change either.
            if not security_manager.checkPermission(MANAGE_PORTAL, portal):
                raise Forbidden("Only a Manager can change when a Manager expires.")
            if value and not self._another_lasting_manager(user_id):
                raise Forbidden(
                    "This is the only Manager with no expiry date. "
                    "Clear another Manager's date first."
                )
        self.set_expiry(user_id, value)
        logger.info("Account expiry for %s set to %r", user_id, value or None)

    def _another_lasting_manager(self, user_id):
        """Whether a Manager other than this one has no expiry date."""
        pas = self._getPAS()
        for info in pas.searchUsers():
            other_id = info.get("id")
            if not other_id or other_id == user_id or self.get_expiry(other_id):
                continue
            other = pas.getUserById(other_id)
            if other is not None and "Manager" in other.getRoles():
                return True
        return False

    @security.private
    def deleteUser(self, user_id):
        for storage in (self._expiry, self._notified, self._warned):
            if user_id in storage:
                del storage[user_id]

    # IAuthenticationPlugin

    @security.private
    def authenticateCredentials(self, credentials):
        """Never authenticates. Blanks the credentials of an expired account."""
        if not self.has_dates():
            return None
        if credentials.get("token"):
            user_ids = self._user_ids_for_token(credentials["token"])
            key, blank = "token", ""
        elif credentials.get("source") == "plone.session" and credentials.get("cookie"):
            user_ids = self._user_ids_for_ticket(credentials["cookie"])
            key, blank = "cookie", b""
        elif credentials.get("login") and credentials.get("password") is not None:
            user_ids = self._user_ids_for_login(credentials["login"])
            key, blank = "password", None
        else:
            return None
        for user_id in user_ids:
            if is_expired(self.get_expiry(user_id)):
                # A token or cookie comes with every request the browser
                # makes, so only a password is worth a line in the log.
                level = logging.INFO if key == "password" else logging.DEBUG
                logger.log(
                    level, "Refused %s for %s: the account has expired", key, user_id
                )
                credentials[key] = blank
                break
        return None

    def _user_ids_for_login(self, login):
        pas = self._getPAS()
        try:
            found = pas.searchUsers(login=login, exact_match=True)
        except Exception:
            logger.exception("Couldn't look up the login %s", login)
            return []
        return [info["id"] for info in found if info.get("id")]

    def _user_ids_for_token(self, token):
        """The user a JWT says it is for.

        Read straight from the token, without checking its signature: it's
        only used to refuse a token, never to accept one, and this way it
        doesn't depend on how plone.restapi's own plugin is named or built.
        """
        try:
            if isinstance(token, bytes):
                token = token.decode("ascii")
            payload_part = token.split(".")[1]
            payload_part += "=" * (-len(payload_part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_part))
        except Exception:
            return []
        if not isinstance(payload, dict):
            return []
        subject = payload.get("sub")
        return [subject] if subject and isinstance(subject, str) else []

    def _user_ids_for_ticket(self, ticket):
        try:
            return [tktauth.splitTicket(ticket)[1]]
        except Exception:
            return []


InitializeClass(UserExpiryPlugin)
