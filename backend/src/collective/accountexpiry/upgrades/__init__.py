"""Upgrade steps."""

from collective.accountexpiry.install import ensure_storages
from plone import api


def add_warned_storage(context=None):
    """1000 to 1001: plugins made before the warning emails get their record."""
    ensure_storages(api.portal.get().acl_users)
