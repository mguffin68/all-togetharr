from all_togetharr.indexers.cardigann.detect import detect_empty_reason


def test_logout_page_is_not_unauthorized():
    assert detect_empty_reason(
        '<a href="logout.php">x</a>',
        login_test_selector='a[href="logout.php"]',
        no_results_message=None,
    ) is None


def test_login_page_is_unauthorized():
    assert detect_empty_reason(
        '<form id="login"></form>',
        login_test_selector='a[href="logout.php"]',
        no_results_message=None,
    ) == "unauthorized"


def test_login_page_is_not_unauthorized_when_json():
    assert detect_empty_reason(
        '<form id="login"></form>',
        login_test_selector='a[href="logout.php"]',
        no_results_message=None,
        is_json=True,
    ) is None


def test_exact_no_results_message():
    assert detect_empty_reason(
        "No results",
        login_test_selector=None,
        no_results_message="No results",
    ) == "no_results"


def test_no_results_message_requires_exact_match():
    assert detect_empty_reason(
        " No results",
        login_test_selector=None,
        no_results_message="No results",
    ) is None


def test_empty_body_matches_empty_message():
    assert detect_empty_reason(
        "",
        login_test_selector=None,
        no_results_message="",
    ) == "no_results"


def test_empty_body_without_message_is_none():
    assert detect_empty_reason(
        "",
        login_test_selector=None,
        no_results_message=None,
    ) is None


def test_login_page_equal_to_message_is_unauthorized():
    assert detect_empty_reason(
        '<form id="login"></form>',
        login_test_selector='a[href="logout.php"]',
        no_results_message='<form id="login"></form>',
    ) == "unauthorized"


def test_empty_login_selector_is_never_unauthorized():
    assert detect_empty_reason(
        '<form id="login"></form>',
        login_test_selector="",
        no_results_message=None,
    ) is None


def test_json_body_equal_to_message_is_no_results():
    body = '{"error": "No results"}'
    assert detect_empty_reason(
        body,
        login_test_selector='a[href="logout.php"]',
        no_results_message=body,
        is_json=True,
    ) == "no_results"


def test_matching_login_selector_with_message_is_no_results():
    body = '<a href="logout.php">No results</a>'
    assert detect_empty_reason(
        body,
        login_test_selector='a[href="logout.php"]',
        no_results_message=body,
    ) == "no_results"
