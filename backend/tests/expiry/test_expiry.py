from collective.accountexpiry.expiry import FIELD
from collective.accountexpiry.expiry import PLUGIN_ID
from collective.accountexpiry.expiry import site_today
from datetime import timedelta
from plone import api
from plone.app.testing import setRoles
from plone.app.testing import SITE_OWNER_NAME
from plone.app.testing import SITE_OWNER_PASSWORD
from plone.app.testing import TEST_USER_ID
from plone.restapi.testing import RelativeSession
from Products.CMFPlone.tests.utils import MockMailHost
from Products.MailHost.interfaces import IMailHost
from zope.component import getSiteManager

import email
import email.header
import pytest
import transaction


PASSWORD = "secret-password-123"  # noqa: S105
USERS = {
    "boss": ("Manager", "boss@example.org", "The Boss"),
    "siteadmin": ("Site Administrator", "siteadmin@example.org", "Site Admin"),
    "editor": ("Editor", "editor@example.org", "An Editor"),
    "eliza": ("Member", "eliza@example.org", "Eliza Member"),
}


def days(n):
    return (site_today() + timedelta(days=n)).isoformat()


@pytest.fixture
def portal(functional):
    portal = functional["portal"]
    setRoles(portal, TEST_USER_ID, ["Manager"])
    for user_id, (role, mail, fullname) in USERS.items():
        api.user.create(
            username=user_id,
            email=mail,
            password=PASSWORD,
            roles=[role],
            properties={"fullname": fullname},
        )
    portal._original_MailHost = portal.MailHost
    mailhost = MockMailHost("MailHost")
    portal.MailHost = mailhost
    getSiteManager(portal).registerUtility(mailhost, provided=IMailHost)
    api.portal.set_registry_record("plone.email_from_address", "site@example.org")
    api.portal.set_registry_record("plone.email_from_name", "Example Society")
    api.portal.set_registry_record("plone.site_title", "Example Society")
    transaction.commit()
    yield portal
    portal.MailHost = portal._original_MailHost
    getSiteManager(portal).registerUtility(portal.MailHost, provided=IMailHost)
    transaction.commit()


@pytest.fixture
def plugin(portal):
    return portal.acl_users[PLUGIN_ID]


def session(portal, user_id=None, password=PASSWORD):
    s = RelativeSession(portal.absolute_url())
    s.headers.update({"Accept": "application/json"})
    if user_id:
        s.auth = (user_id, password)
    return s


@pytest.fixture
def boss(portal):
    s = session(portal, "boss")
    yield s
    s.close()


def set_expiry(boss, user_id, value):
    response = boss.patch(f"@users/{user_id}", json={FIELD: value})
    assert response.status_code == 204, response.text
    transaction.begin()


def login(portal, user_id):
    with session(portal) as s:
        return s.post("@login", json={"login": user_id, "password": PASSWORD})


class TestSetup:
    def test_plugin_comes_first(self, portal):
        from collective.accountexpiry.install import INTERFACES

        plugins = portal.acl_users.plugins
        for iface in INTERFACES:
            assert plugins.listPluginIds(iface)[0] == PLUGIN_ID

    def test_install_is_repeatable(self, portal):
        from collective.accountexpiry.install import install

        install()
        install()
        from plone.app.users.browser.schemaeditor import serialize_ttw_schema

        schema = serialize_ttw_schema()
        assert schema.count(f'name="{FIELD}"') == 1
        assert 'name="home_page"' in schema

    def test_managers_see_the_field(self, boss):
        schema = boss.get("@userschema").json()
        assert FIELD in schema["properties"]
        assert schema["properties"][FIELD]["widget"] == "date"

    def test_site_admins_see_the_field(self, portal):
        with session(portal, "siteadmin") as s:
            r = s.get("@userschema")
            assert FIELD in r.json()["properties"]

    def test_users_dont_see_the_field(self, portal):
        with session(portal, "eliza") as s:
            schema = s.get("@userschema").json()
        assert FIELD not in schema["properties"]
        assert "fullname" in schema["properties"]


class TestSettingTheDate:
    def test_manager_sets_and_sees_it(self, portal, boss, plugin):
        set_expiry(boss, "eliza", days(30))
        assert plugin.get_expiry("eliza") == days(30)
        user = boss.get("@users/eliza").json()
        assert user[FIELD] == days(30)
        listed = boss.get("@users").json()
        if isinstance(listed, dict):
            # plone.restapi 10 lists users in batches, under "items".
            listed = listed["items"]
        listed = {u["id"]: u for u in listed}
        assert listed["eliza"][FIELD] == days(30)
        assert listed["editor"][FIELD] in ("", None)

    def test_site_admin_can_set_it(self, portal, plugin):
        with session(portal, "siteadmin") as s:
            response = s.patch("@users/eliza", json={FIELD: days(5)})
        assert response.status_code == 204
        transaction.begin()
        assert plugin.get_expiry("eliza") == days(5)

    def test_clearing_it(self, portal, boss, plugin):
        set_expiry(boss, "eliza", days(30))
        set_expiry(boss, "eliza", None)
        assert plugin.get_expiry("eliza") == ""

    def test_set_when_adding_a_user(self, portal, boss, plugin):
        response = boss.post(
            "@users",
            json={
                "username": "newbie",
                "email": "newbie@example.org",
                "password": PASSWORD,
                FIELD: days(10),
            },
        )
        assert response.status_code == 201, response.text
        transaction.begin()
        assert plugin.get_expiry("newbie") == days(10)

    def test_users_cant_change_their_own(self, portal, boss, plugin):
        set_expiry(boss, "eliza", days(3))
        with session(portal, "eliza") as s:
            response = s.patch("@users/eliza", json={FIELD: days(300)})
            assert response.status_code == 401
            response = s.patch("@users/eliza", json={FIELD: None})
            assert response.status_code == 401
            # Saving their other details, with the same date, still works.
            response = s.patch(
                "@users/eliza", json={"fullname": "Eliza M.", FIELD: days(3)}
            )
            assert response.status_code == 204
        transaction.begin()
        assert plugin.get_expiry("eliza") == days(3)
        assert api.user.get(userid="eliza").getProperty("fullname") == "Eliza M."

    def test_site_admin_cant_set_a_managers(self, portal, plugin):
        with session(portal, "siteadmin") as s:
            response = s.patch("@users/boss", json={FIELD: days(-1)})
        assert response.status_code == 403
        transaction.begin()
        assert plugin.get_expiry("boss") == ""
        assert login(portal, "boss").status_code == 200

    def test_manager_can_set_a_managers(self, portal, boss, plugin):
        # The test user is a Manager too, with no date.
        set_expiry(boss, "boss", days(30))
        assert plugin.get_expiry("boss") == days(30)

    def test_last_manager_keeps_no_date(self, portal, boss, plugin):
        setRoles(portal, TEST_USER_ID, ["Member"])
        transaction.commit()
        response = boss.patch("@users/boss", json={FIELD: days(30)})
        assert response.status_code == 403
        transaction.begin()
        assert plugin.get_expiry("boss") == ""
        # Other people can still be given one.
        set_expiry(boss, "eliza", days(30))


class TestLoggingIn:
    def test_no_date(self, portal):
        assert login(portal, "eliza").status_code == 200

    def test_future_date(self, portal, boss):
        set_expiry(boss, "eliza", days(1))
        assert login(portal, "eliza").status_code == 200

    def test_last_day_still_works(self, portal, boss):
        set_expiry(boss, "eliza", days(0))
        assert login(portal, "eliza").status_code == 200

    def test_expired(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        assert login(portal, "eliza").status_code == 401
        # Others are not affected.
        assert login(portal, "editor").status_code == 200

    def test_expired_basic_auth(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        with session(portal, "eliza") as s:
            assert s.get("@users/eliza").status_code == 401

    def test_token_stops_working(self, portal, boss):
        token = login(portal, "eliza").json()["token"]
        with session(portal) as s:
            s.headers["Authorization"] = f"Bearer {token}"
            assert s.get("@users/eliza").status_code == 200
            set_expiry(boss, "eliza", days(-1))
            assert s.get("@users/eliza").status_code == 401
            # Public pages still work, as for anyone.
            assert s.get("").status_code == 200

    def test_clearing_lets_them_back_in(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        assert login(portal, "eliza").status_code == 401
        set_expiry(boss, "eliza", "")
        assert login(portal, "eliza").status_code == 200

    def test_site_owner_unaffected(self, portal):
        with session(portal, SITE_OWNER_NAME, SITE_OWNER_PASSWORD) as s:
            assert s.get("@users").status_code == 200

    def test_token_is_read_without_checking_it(self, portal, plugin):
        token = login(portal, "eliza").json()["token"]
        assert plugin._user_ids_for_token(token) == ["eliza"]
        assert plugin._user_ids_for_token(token.encode()) == ["eliza"]
        for junk in ("", "abc", "a.b.c", "a.e30.c", b"\xff.\xff.\xff"):
            assert plugin._user_ids_for_token(junk) == []


class TestSafetyNet:
    """For ways of signing in whose credentials the plugin can't read."""

    @pytest.fixture
    def as_user(self, portal):
        from AccessControl.SecurityManagement import getSecurityManager
        from AccessControl.SecurityManagement import newSecurityManager
        from AccessControl.SecurityManagement import setSecurityManager

        before = getSecurityManager()

        def switch(user):
            newSecurityManager(None, user)

        yield switch
        setSecurityManager(before)

    def test_expired_user_is_refused(self, portal, boss, plugin, as_user):
        from collective.accountexpiry.enforce import refuse_expired_user
        from zExceptions import Forbidden

        set_expiry(boss, "editor", days(-1))
        as_user(portal.acl_users.getUserById("eliza"))
        refuse_expired_user(None)
        set_expiry(boss, "eliza", days(0))
        refuse_expired_user(None)
        set_expiry(boss, "eliza", days(-1))
        with pytest.raises(Forbidden):
            refuse_expired_user(None)

    def test_zope_users_are_left_alone(self, portal, boss, plugin, as_user):
        from collective.accountexpiry.enforce import refuse_expired_user

        plugin.set_expiry(SITE_OWNER_NAME, days(-1))
        as_user(portal.aq_parent.acl_users.getUser(SITE_OWNER_NAME))
        refuse_expired_user(None)

    def test_visitors_are_left_alone(self, portal, boss, plugin, as_user):
        from AccessControl.SpecialUsers import nobody
        from collective.accountexpiry.enforce import refuse_expired_user

        set_expiry(boss, "eliza", days(-1))
        as_user(nobody)
        refuse_expired_user(None)


class TestNotifications:
    def run(self, portal):
        from collective.accountexpiry.notify import notify_expired_users

        transaction.begin()
        portal.MailHost.reset()
        sent = notify_expired_users()
        transaction.commit()
        return sent, [email.message_from_bytes(m) for m in portal.MailHost.messages]

    def test_nothing_due(self, portal, boss):
        set_expiry(boss, "eliza", days(0))
        sent, messages = self.run(portal)
        assert sent == [] and messages == []

    def test_expired_once(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        sent, messages = self.run(portal)
        assert sent == ["eliza"]
        assert sorted(m["To"] for m in messages) == [
            "boss@example.org",
            "siteadmin@example.org",
        ]
        message = messages[0]
        subject = str(
            email.header.make_header(email.header.decode_header(message["Subject"]))
        )
        assert subject == "Eliza Member's account on Example Society has expired"
        body = message.get_payload(decode=True).decode()
        assert "eliza@example.org" in body
        assert "on Example Society expired at the end of" in body
        # The site's public address isn't known here, so there's no link.
        assert body.rstrip().endswith("in the Users control panel.")
        assert "http" not in body
        # Not again.
        sent, messages = self.run(portal)
        assert sent == [] and messages == []

    def test_new_date_notifies_again(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        self.run(portal)
        set_expiry(boss, "eliza", days(-2))
        sent, messages = self.run(portal)
        assert sent == ["eliza"] and len(messages) == 2

    def test_expired_admins_arent_told(self, portal, boss):
        set_expiry(boss, "siteadmin", days(-3))
        set_expiry(boss, "eliza", days(-1))
        sent, messages = self.run(portal)
        assert sorted(sent) == ["eliza", "siteadmin"]
        assert {m["To"] for m in messages} == {"boss@example.org"}

    def test_view_refuses_visitors(self, portal):
        with session(portal) as s:
            s.headers["X-Forwarded-For"] = "203.0.113.9"
            response = s.get("@@notify-expired-users")
        assert response.status_code == 401

    def test_view_from_the_server(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        with session(portal) as s:
            response = s.get("@@notify-expired-users")
        assert response.status_code == 200
        assert "1 expired" in response.text

    def test_view_for_a_manager(self, portal, boss):
        response = boss.get(
            "@@notify-expired-users", headers={"X-Forwarded-For": "203.0.113.9"}
        )
        assert response.status_code == 200

    @pytest.mark.parametrize(
        "header",
        ["X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP", "Forwarded", "Via"],
    )
    def test_view_refuses_anything_proxied(self, portal, header):
        with session(portal) as s:
            response = s.get("@@notify-expired-users", headers={header: "x"})
        assert response.status_code == 401

    def test_view_refuses_the_public_address(self, portal):
        """A proxy that adds no headers still asks for the public site."""
        with session(portal) as s:
            response = s.get(
                "@@notify-expired-users", headers={"Host": "www.example.org"}
            )
        assert response.status_code == 401

    def test_view_with_a_token(self, portal, boss, monkeypatch):
        from collective.accountexpiry.notify import TOKEN_ENV
        from collective.accountexpiry.notify import TOKEN_HEADER

        monkeypatch.setenv(TOKEN_ENV, "a-long-secret")
        with session(portal) as s:
            # From the server itself isn't enough any more.
            assert s.get("@@notify-expired-users").status_code == 401
            wrong = {TOKEN_HEADER: "a-long-secret-not"}
            assert s.get("@@notify-expired-users", headers=wrong).status_code == 401
            # With the token, it can come from anywhere.
            right = {TOKEN_HEADER: "a-long-secret", "X-Forwarded-For": "203.0.113.9"}
            assert s.get("@@notify-expired-users", headers=right).status_code == 200
        # A Manager doesn't need it.
        assert boss.get("@@notify-expired-users").status_code == 200


class TestTheLink:
    """The link to the Users control panel in the emails to the admins."""

    def volto(self, value):
        from plone.registry import field
        from plone.registry import Record

        registry = api.portal.get_tool("portal_registry")
        registry.records["volto.frontend_domain"] = Record(
            field.TextLine(title="Frontend domain"), value
        )

    def test_is_local_url(self):
        from collective.accountexpiry.notify import is_local_url

        for url in (
            "http://localhost:8080/Plone",
            "http://127.0.0.1:8080",
            "http://[::1]:8080",
            "http://site.localhost:3000",
            "localhost:3000",
            "",
        ):
            assert is_local_url(url), url
        for url in (
            "https://example.org",
            "https://localhost.example.org",
            "https://notlocalhost.org/localhost",
            "www.example.org",
        ):
            assert not is_local_url(url), url

    def test_none_when_the_address_isnt_known(self, portal):
        from collective.accountexpiry.notify import users_url

        assert users_url() == ""
        self.volto("http://localhost:3000")
        assert users_url() == ""

    def test_classic(self, portal):
        from collective.accountexpiry.notify import users_url

        portal.REQUEST.setServerURL("https", "intranet.example.org", "8443")
        assert users_url() == (
            f"https://intranet.example.org:8443/{portal.getId()}/@@usergroup-userprefs"
        )

    def test_volto(self, portal):
        from collective.accountexpiry.notify import message_for
        from collective.accountexpiry.notify import users_url

        self.volto("https://www.example.org/")
        assert users_url() == "https://www.example.org/controlpanel/users"
        _, body = message_for(api.user.get(userid="eliza"), days(-1))
        assert body.endswith(
            "in the Users control panel:\nhttps://www.example.org/controlpanel/users\n"
        )

    def test_volto_on_the_backends_address(self, portal):
        from collective.accountexpiry.notify import users_url

        self.volto("http://localhost:3000")
        portal.REQUEST.setServerURL("https", "www.example.org", "8443")
        assert users_url() == (
            f"https://www.example.org:8443/{portal.getId()}/controlpanel/users"
        )


def subject_of(message):
    return str(email.header.make_header(email.header.decode_header(message["Subject"])))


class TestWarnings:
    def run(self, portal, monkeypatch=None, days_later=0):
        from collective.accountexpiry import notify

        if monkeypatch is not None:
            later = site_today() + timedelta(days=days_later)
            monkeypatch.setattr(notify, "site_today", lambda: later)
        transaction.begin()
        portal.MailHost.reset()
        sent = notify.warn_expiring_users()
        transaction.commit()
        messages = [email.message_from_bytes(m) for m in portal.MailHost.messages]
        return sent, messages

    def to(self, messages):
        return sorted(m["To"] for m in messages)

    def test_nothing_until_14_days(self, portal, boss):
        set_expiry(boss, "eliza", days(15))
        assert self.run(portal) == ([], [])

    def test_14_days_before(self, portal, boss):
        set_expiry(boss, "eliza", days(14))
        sent, messages = self.run(portal)
        assert sorted(sent) == [("eliza", "admin"), ("eliza", "user-first")]
        assert self.to(messages) == [
            "boss@example.org",
            "eliza@example.org",
            "siteadmin@example.org",
        ]
        to_user = next(m for m in messages if m["To"] == "eliza@example.org")
        assert subject_of(to_user).startswith(
            "Your account on Example Society expires on "
        )
        body = to_user.get_payload(decode=True).decode()
        assert "Hello Eliza Member," in body
        assert "in 14 days" in body
        to_admin = next(m for m in messages if m["To"] == "boss@example.org")
        assert subject_of(to_admin).startswith(
            "Eliza Member's account on Example Society"
        )
        body = to_admin.get_payload(decode=True).decode()
        assert "They are being emailed about it too." in body
        assert "in 14 days." in body
        assert "in the Users control panel." in body
        # Not again the next day.
        assert self.run(portal) == ([], [])

    def test_the_day_before(self, portal, boss, monkeypatch):
        set_expiry(boss, "eliza", days(14))
        self.run(portal)
        assert self.run(portal, monkeypatch, 12) == ([], [])
        sent, messages = self.run(portal, monkeypatch, 13)
        assert sent == [("eliza", "user-last")]
        assert self.to(messages) == ["eliza@example.org"]
        body = messages[0].get_payload(decode=True).decode()
        assert "at the end of tomorrow" in body
        assert self.run(portal, monkeypatch, 14) == ([], [])

    def test_date_set_late(self, portal, boss):
        set_expiry(boss, "eliza", days(5))
        sent, _ = self.run(portal)
        assert sorted(sent) == [("eliza", "admin"), ("eliza", "user-first")]

    def test_date_set_for_today(self, portal, boss):
        set_expiry(boss, "eliza", days(0))
        sent, messages = self.run(portal)
        assert sorted(sent) == [("eliza", "admin"), ("eliza", "user-last")]
        to_user = next(m for m in messages if m["To"] == "eliza@example.org")
        assert "at the end of today" in to_user.get_payload(decode=True).decode()

    def test_new_date_starts_over(self, portal, boss):
        set_expiry(boss, "eliza", days(10))
        self.run(portal)
        set_expiry(boss, "eliza", days(12))
        sent, _ = self.run(portal)
        assert sorted(sent) == [("eliza", "admin"), ("eliza", "user-first")]

    def test_expired_accounts_arent_warned(self, portal, boss):
        set_expiry(boss, "eliza", days(-1))
        assert self.run(portal) == ([], [])

    def test_user_without_email(self, portal, boss):
        api.user.get(userid="eliza").setMemberProperties({"email": ""})
        transaction.commit()
        set_expiry(boss, "eliza", days(14))
        sent, messages = self.run(portal)
        assert sent == [("eliza", "admin")]
        assert self.to(messages) == ["boss@example.org", "siteadmin@example.org"]
        body = messages[0].get_payload(decode=True).decode()
        assert "They have no email address" in body
        assert "no email address)" in body
        # Their own warning stays due, and goes once they have an address.
        assert self.run(portal) == ([], [])
        api.user.get(userid="eliza").setMemberProperties({"email": "eliza@example.org"})
        transaction.commit()
        sent, messages = self.run(portal)
        assert sent == [("eliza", "user-first")]
        assert self.to(messages) == ["eliza@example.org"]
        assert self.run(portal) == ([], [])

    def test_admins_are_worked_out_once(self, portal, boss, monkeypatch):
        from collective.accountexpiry import notify

        calls = []
        real = notify.admin_addresses

        def counted():
            calls.append(1)
            return real()

        monkeypatch.setattr(notify, "admin_addresses", counted)
        for user_id in ("eliza", "editor", "siteadmin"):
            set_expiry(boss, user_id, days(14))
        sent, messages = self.run(portal)
        assert len(sent) == 6
        assert len(calls) == 1
        # An admin isn't told about themselves.
        about_siteadmin = [
            m for m in messages if subject_of(m).startswith("Site Admin's account")
        ]
        assert self.to(about_siteadmin) == ["boss@example.org"]

    def test_admin_gets_the_user_warning(self, portal, boss):
        set_expiry(boss, "siteadmin", days(14))
        _, messages = self.run(portal)
        to_siteadmin = [m for m in messages if m["To"] == "siteadmin@example.org"]
        assert len(to_siteadmin) == 1
        assert subject_of(to_siteadmin[0]).startswith("Your account")
        assert "boss@example.org" in self.to(messages)

    def test_users_see_their_own_date(self, portal, boss):
        set_expiry(boss, "eliza", days(10))
        with session(portal, "eliza") as s:
            assert s.get("@users/eliza").json()[FIELD] == days(10)

    def test_view_sends_warnings(self, portal, boss):
        set_expiry(boss, "eliza", days(3))
        with session(portal) as s:
            response = s.get("@@notify-expired-users")
        assert response.status_code == 200
        assert "Sent 2 warning(s)" in response.text

    def test_plugin_from_before_warnings(self, portal, boss, plugin):
        from collective.accountexpiry.upgrades import add_warned_storage

        del plugin._warned
        add_warned_storage()
        transaction.commit()
        set_expiry(boss, "eliza", days(14))
        sent, _ = self.run(portal)
        assert len(sent) == 2
        assert self.run(portal) == ([], [])


class TestLanguage:
    def test_catalog_language(self, portal):
        from collective.accountexpiry.notify import catalog_language

        assert catalog_language("no.such.domain", "de") == "en"
        assert catalog_language("collective.accountexpiry", "") == "en"
        assert catalog_language("collective.accountexpiry", "xx") == "en"

    def test_dates(self, portal):
        from collective.accountexpiry.notify import long_date
        from collective.accountexpiry.notify import short_date
        from datetime import date

        day = date(2027, 3, 1)
        assert short_date(day) == "1 March 2027"
        assert long_date(day) == "Monday 1 March 2027"
        assert long_date(day, "xx") == "Monday 1 March 2027"

    def test_the_users_own_language(self, portal):
        from collective.accountexpiry.notify import language_of

        eliza = api.user.get(userid="eliza")
        assert language_of(eliza) == "en"
        eliza.setMemberProperties({"language": "de"})
        assert language_of(api.user.get(userid="eliza")) == "de"

    def test_every_message_is_in_every_catalog(self):
        """With the same ${placeholders} as the English."""
        from pathlib import Path

        import collective.accountexpiry
        import re

        package = Path(collective.accountexpiry.__file__).parent
        source = (package / "notify.py").read_text(encoding="utf-8")
        used = set(re.findall(r'_\(\s*"(mail_[a-z_]+)"', source))
        assert len(used) > 10
        entry = re.compile(
            r'#\. Default: "(?P<default>.*)"\n(?:#.*\n)*'
            r'msgid "(?P<msgid>.*)"\nmsgstr "(?P<msgstr>.*)"'
        )
        catalogs = sorted((package / "locales").glob("*/LC_MESSAGES/*.po"))
        assert len(catalogs) >= 5
        for catalog in catalogs:
            found = {
                m["msgid"]: (m["default"], m["msgstr"])
                for m in entry.finditer(catalog.read_text(encoding="utf-8"))
            }
            assert used <= set(found), catalog
            if catalog.parent.parent.name == "en":
                continue
            for msgid in used:
                default, msgstr = found[msgid]
                assert msgstr, (catalog, msgid)
                placeholders = re.compile(r"\$\{[a-z]+\}")
                assert sorted(placeholders.findall(msgstr)) == sorted(
                    placeholders.findall(default)
                ), (catalog, msgid)


class TestClassicForms:
    """Classic UI: only people who can manage users get the field."""

    def page(self, portal, user_id, path):
        with session(portal, user_id) as s:
            response = s.get(path, headers={"Accept": "text/html"})
        assert response.status_code == 200, response.text[:500]
        return response.text

    def test_not_on_your_own_form(self, portal):
        page = self.page(portal, "eliza", "@@personal-information")
        assert "form.widgets.fullname" in page
        assert f"form.widgets.{FIELD}" not in page

    def test_form_opens_for_a_user_with_a_date(self, portal, boss):
        """The date is kept as text, which the date widget can't take."""
        set_expiry(boss, "eliza", days(30))
        for user_id in ("boss", "siteadmin"):
            page = self.page(portal, user_id, "@@user-information?userid=eliza")
            assert f'name="form.widgets.{FIELD}"' in page
            assert f'value="{days(30)}"' in page
        # Their own form still opens too, without it.
        page = self.page(portal, "eliza", "@@personal-information")
        assert f"form.widgets.{FIELD}" not in page

    def test_admin_saves_a_date_on_the_form(self, portal, plugin):
        import re

        with session(portal, "siteadmin") as s:
            s.headers["Accept"] = "text/html"
            page = s.get("@@user-information?userid=eliza").text
            token = re.search(r'name="_authenticator" value="([^"]+)"', page)
            response = s.post(
                "@@user-information?userid=eliza",
                data={
                    "form.widgets.fullname": "Eliza Member",
                    "form.widgets.email": "eliza@example.org",
                    f"form.widgets.{FIELD}": days(20),
                    "form.buttons.save": "Save",
                    "_authenticator": token.group(1),
                },
            )
        assert response.status_code == 200, response.text[:500]
        transaction.begin()
        assert plugin.get_expiry("eliza") == days(20)
        # And it's the user in the form whose date changed, not the admin's.
        assert plugin.get_expiry("siteadmin") == ""

    def test_on_the_form_for_admins(self, portal):
        for user_id in ("boss", "siteadmin"):
            page = self.page(portal, user_id, "@@user-information?userid=eliza")
            assert "form.widgets.fullname" in page
            assert f"form.widgets.{FIELD}" in page


class TestClassicSessionCookie:
    def test_expired_ticket_is_blanked(self, portal, boss, plugin):
        from plone.session import tktauth

        ticket = tktauth.createTicket(b"secret", "eliza")
        credentials = {"source": "plone.session", "cookie": ticket}
        plugin.authenticateCredentials(credentials)
        assert credentials["cookie"] == ticket
        set_expiry(boss, "eliza", days(-1))
        plugin = portal.acl_users[PLUGIN_ID]
        plugin.authenticateCredentials(credentials)
        assert credentials["cookie"] == b""
