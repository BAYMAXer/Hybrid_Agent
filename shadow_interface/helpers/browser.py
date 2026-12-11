"""Compatibility imports for the original browser helper module."""

from .browser_actions import (
    click_element,
    fill_element,
    select_option,
    wait_for_element,
)
from .browser_cdp import (
    cdp_call,
    cdp_eval,
    wait_for,
)
from .browser_page import (
    page_screenshot,
    page_snapshot,
    page_text,
)
from .browser_tabs import (
    activate_tab,
    chrome_active_tab,
    close_tab,
    get_chrome_targets,
    list_tabs,
    open_new_tab,
)


_compatibility_only = True
