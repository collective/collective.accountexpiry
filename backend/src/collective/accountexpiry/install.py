"""Install the expiry plugin and the "Expiry date" field in the user schema."""

from BTrees.OOBTree import OOBTree
from collective.accountexpiry.expiry import FIELD
from collective.accountexpiry.expiry import PLUGIN_ID
from collective.accountexpiry.plugin import UserExpiryPlugin
from lxml import etree
from plone import api
from plone.app.users.browser.schemaeditor import applySchema
from plone.app.users.browser.schemaeditor import serialize_ttw_schema
from Products.PluggableAuthService.interfaces.plugins import IAuthenticationPlugin
from Products.PluggableAuthService.interfaces.plugins import IPropertiesPlugin

import logging


logger = logging.getLogger(__name__)

# The plugin also provides IMutablePropertiesPlugin, which isn't a plugin type
# to activate: property sheets find their plugin by its id.
INTERFACES = (
    IAuthenticationPlugin,
    IPropertiesPlugin,
)

SCHEMA_NS = "http://namespaces.plone.org/supermodel/schema"
USERS_NS = "http://namespaces.plone.org/supermodel/users"

# "In User Profile" puts it in the schema that Site Administrators get too
# (without it, only people with "Manage portal" do). Our @userschema
# (services.py) leaves it out for people who can't manage users, so it isn't
# on their personal information form.
FIELD_XML = f"""\
<field xmlns="{SCHEMA_NS}" xmlns:users="{USERS_NS}"
       name="{FIELD}" type="zope.schema.Date" users:forms="In User Profile">
  <description>
    The user can't log in after this day ends.
    Leave it empty for an account that doesn't expire.
  </description>
  <required>False</required>
  <title>Expiry date</title>
</field>
"""


def install_plugin(portal=None):
    portal = portal or api.portal.get()
    pas = portal.acl_users
    if PLUGIN_ID not in pas.objectIds():
        pas._setObject(PLUGIN_ID, UserExpiryPlugin(PLUGIN_ID))
        logger.info("Added the %s PAS plugin", PLUGIN_ID)
    plugin = ensure_storages(pas)
    plugins = pas.plugins
    for iface in INTERFACES:
        if PLUGIN_ID not in plugins.listPluginIds(iface):
            plugins.activatePlugin(iface, PLUGIN_ID)
        # First: its properties win, and it sees credentials before the
        # plugins that check them.
        while plugins.listPluginIds(iface)[0] != PLUGIN_ID:
            plugins.movePluginsUp(iface, [PLUGIN_ID])
    return plugin


def ensure_storages(pas):
    """Give a plugin made by an earlier version the storage it lacks."""
    plugin = pas[PLUGIN_ID]
    for name in ("_expiry", "_notified", "_warned"):
        if getattr(plugin, name, None) is None:
            setattr(plugin, name, OOBTree())
            logger.info("Added %s to the %s PAS plugin", name, PLUGIN_ID)
    return plugin


def add_schema_field():
    """Add the field to the member schema, keeping the fields already there."""
    current = serialize_ttw_schema()
    tree = etree.fromstring(current.encode("utf-8"))
    schema = tree.find(f"{{{SCHEMA_NS}}}schema")
    if schema is None:
        schema = etree.SubElement(tree, f"{{{SCHEMA_NS}}}schema")
    if any(f.get("name") == FIELD for f in schema.findall(f"{{{SCHEMA_NS}}}field")):
        return False
    schema.append(etree.fromstring(FIELD_XML))
    applySchema(etree.tostring(tree, encoding="unicode"))
    logger.info("Added %s to the member schema", FIELD)
    return True


def remove_schema_field():
    current = serialize_ttw_schema()
    tree = etree.fromstring(current.encode("utf-8"))
    schema = tree.find(f"{{{SCHEMA_NS}}}schema")
    if schema is None:
        return
    for field in schema.findall(f"{{{SCHEMA_NS}}}field"):
        if field.get("name") == FIELD:
            schema.remove(field)
            applySchema(etree.tostring(tree, encoding="unicode"))
            return


def install(context=None):
    install_plugin()
    add_schema_field()


def uninstall(context=None):
    remove_schema_field()
    pas = api.portal.get().acl_users
    if PLUGIN_ID in pas.objectIds():
        pas._delObject(PLUGIN_ID)
