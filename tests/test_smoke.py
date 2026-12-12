"""
Smoke test: every GET page without URL parameters renders without a server error,
for an admin and for a teacher. Catches broken imports/names after refactors.
"""
import pytest


def _simple_get_routes(app):
    return sorted(
        rule.rule for rule in app.url_map.iter_rules()
        if 'GET' in rule.methods and not rule.arguments and rule.endpoint != 'static'
        and rule.rule != '/logout'
    )


@pytest.mark.parametrize('who', ['admin_client', 'user_client'])
def test_every_simple_page_renders(app, who, request, monkeypatch):
    # Templates render form.csrf_token, which only exists with CSRF on (as in
    # production). GET requests don't need a token, so turn it on here.
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    client = request.getfixturevalue(who)
    routes = _simple_get_routes(app)
    assert len(routes) > 10
    failures = {}
    for url in routes:
        status = client.get(url).status_code
        if status >= 500:
            failures[url] = status
    assert failures == {}
