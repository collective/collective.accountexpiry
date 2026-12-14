from collective.accountexpiry import PACKAGE_NAME


class TestSetupInstall:
    def test_addon_installed(self, installer):
        """Test if collective.accountexpiry is installed."""
        assert installer.is_product_installed(PACKAGE_NAME) is True

    def test_browserlayer(self, browser_layers):
        """Test that IBrowserLayer is registered."""
        from collective.accountexpiry.interfaces import IBrowserLayer

        assert IBrowserLayer in browser_layers

    def test_latest_version(self, profile_last_version):
        """Test latest version of default profile."""
        assert profile_last_version(f"{PACKAGE_NAME}:default") == "1001"

    def test_plugin_installed(self, portal):
        """The expiry plugin is in acl_users."""
        from collective.accountexpiry.expiry import PLUGIN_ID

        assert PLUGIN_ID in portal.acl_users.objectIds()
