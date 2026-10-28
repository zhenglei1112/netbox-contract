# NetBox form compatibility fixtures

These files are unmodified upstream NetBox templates from tags `v4.4.2` and `v4.6.2`.
The source repository is <https://github.com/netbox-community/netbox> (Apache-2.0).
`manifest.json` records the original URLs and Git blob hashes when supplied by the GitHub API.

`testing/check_engineering_pricing.py` renders the plugin's complete edit pages and
HTMX partials against these templates, including grouped/ungrouped and bound/unbound
production forms. The outer NetBox layout and field-rendering tags are substituted;
the form template paths and upstream template control flow are preserved.

Do not add a mock `inc/form.html`: neither target uses that as the generic form renderer.
These checks do not replace integration tests within a complete NetBox/PostgreSQL installation.
