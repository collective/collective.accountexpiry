"""Classic UI: the expiry date on the user data forms.

The field is in the profile schema so that Site Administrators get it when
they edit someone. Two things go wrong with it on Classic UI's forms
(@@personal-information and @@user-information) as it stands:

- people would get it, editable, on their own form, and an error on saving a
  change to it. (@userschema leaves it out for Volto: see services.py.)
- the date is kept as text (YYYY-MM-DD), and Plone's form hands that text to
  the date widget as it is, which fails. So once a user has a date, the form
  for that user can't be opened at all.

So this takes the schema's field out of those forms. For people who can
manage users it puts one back that reads and writes a real date.
"""

from collective.accountexpiry.expiry import FIELD
from collective.accountexpiry.expiry import normalize
from collective.accountexpiry.expiry import parse_date
from collective.accountexpiry.plugin import MANAGE_USERS
from plone import api
from plone.app.users.schema import IUserDataSchema
from plone.z3cform.fieldsets.extensible import FormExtender
from z3c.form.field import Fields
from zope import schema
from zope.interface import implementer
from zope.interface import Interface
from zope.interface.interfaces import IInterface

import contextlib


class IExpiryDateForm(Interface):
    """The expiry date, as the forms edit it."""

    expiry_date = schema.Date(
        title="Expiry date",
        description=(
            "The user can't log in after this day ends. "
            "Leave it empty for an account that doesn't expire."
        ),
        required=False,
    )


@implementer(IExpiryDateForm)
class ExpiryDateFormAdapter:
    """Reads and writes the date of the user a form is about.

    That is the user named in the request, for someone who can manage users,
    and otherwise the user themselves: the same rule as Plone's own forms.
    """

    def __init__(self, context):
        self.context = context

    @property
    def member(self):
        user_id = self.context.REQUEST.form.get("userid")
        if user_id and api.user.has_permission(MANAGE_USERS, obj=self.context):
            return api.user.get(userid=user_id)
        return api.user.get_current()

    @property
    def expiry_date(self):
        try:
            return parse_date(self.member.getProperty(FIELD, ""))
        except ValueError:
            return None

    @expiry_date.setter
    def expiry_date(self, value):
        self.member.setMemberProperties({FIELD: normalize(value)}, force_empty=True)


class ExpiryDateOnUserForms(FormExtender):
    """Swaps the schema's field for one that works, or just takes it out."""

    def update(self):
        user_schema = getattr(self.form, "schema", None)
        if not IInterface.providedBy(user_schema):
            return
        if not user_schema.isOrExtends(IUserDataSchema):
            return
        with contextlib.suppress(KeyError):
            self.remove(FIELD)
        if api.user.has_permission(MANAGE_USERS, obj=api.portal.get()):
            self.add(Fields(IExpiryDateForm))
