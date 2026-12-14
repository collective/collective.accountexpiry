"""A safety net for ways of signing in that the plugin doesn't know.

The plugin blanks the credentials of an expired account when they are a
password, a Volto token or a classic session cookie (see plugin.py). A site
can have other authentication plugins, such as single sign-on from a request
header or an API key, whose credentials it can't read.

So once the publisher has found who the request is from, this checks again.
If the user has expired and still got in, the request is refused.
"""

from AccessControl import getSecurityManager
from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent
from collective.accountexpiry.expiry import is_expired
from collective.accountexpiry.expiry import PLUGIN_ID
from zExceptions import Forbidden
from zope.component.hooks import getSite

import logging


logger = logging.getLogger(__name__)


def site_plugin():
    """The expiry plugin of the site this request is in, and its user folder."""
    site = getSite()
    while site is not None and not hasattr(aq_base(site), "portal_url"):
        site = aq_parent(aq_inner(site))
    if site is None:
        return None, None
    pas = getattr(site, "acl_users", None)
    if pas is None or PLUGIN_ID not in pas.objectIds():
        return None, None
    return pas[PLUGIN_ID], pas


def refuse_expired_user(event):
    """After traversal: refuse a request from a user who has expired."""
    plugin, pas = site_plugin()
    if plugin is None or not plugin.has_dates():
        return
    user = getSecurityManager().getUser()
    user_id = user.getId() if user is not None else None
    if not user_id:
        return
    # Users from another user folder, such as Zope's own, have no date here.
    if aq_base(aq_parent(aq_inner(user))) is not aq_base(pas):
        return
    if not is_expired(plugin.get_expiry(user_id)):
        return
    logger.info("Refused a request from %s: the account has expired", user_id)
    raise Forbidden("This account has expired.")
