"""Capture a self-contained HTML graphic after checking its display widths offline."""


def render_png(document, *, selector, widths, scale, check=None):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(
            offline=True,
            java_script_enabled=False,
            device_scale_factor=scale,
            viewport={"width": widths[-1], "height": 800},
        )
        page.set_content(document)
        for width in widths:
            page.set_viewport_size({"width": width, "height": 800})
            if page.evaluate("document.documentElement.scrollWidth") > width:
                raise ValueError("图表超出显示宽度，请缩短内容")
        graphic = page.locator(selector)
        if check:
            check(graphic)
        image = graphic.screenshot(type="png")
        browser.close()
    return image
