
"""
Async Playwright tools for LangChain / LangGraph.

Install:
    pip install playwright langchain-core
    playwright install chromium

Browser starts ONLY when start_browser is called.
"""

import asyncio
import base64
import json
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from langchain_core.tools import tool
from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
)


# ============================================================
# DIRECTORIES
# ============================================================

BASE_DIR = Path(__file__).resolve().parents[1] / "static"

SCREENSHOT_DIR = BASE_DIR / "screenshots"
DOWNLOAD_DIR = BASE_DIR / "downloads"

SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# BROWSER MANAGER
# ============================================================

class BrowserManager:

    def __init__(self):
        self.pw = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None

        self.pages: list[Page] = []
        self.current = 0

        self.console_logs: list[str] = []
        self.last_dialog: Optional[str] = None

        self._lock = None
        self._loop = None

    def _get_lock(self):
        loop = asyncio.get_running_loop()

        if self._loop is not loop:
            self._loop = loop
            self._lock = asyncio.Lock()

        return self._lock

    @property
    def started(self) -> bool:
        return (
            self.browser is not None
            and self.browser.is_connected()
        )

    def _attach(self, page: Page):

        page.on(
            "console",
            lambda msg: self.console_logs.append(
                f"[{msg.type}] {msg.text}"
            ),
        )

        def on_dialog(dialog):
            self.last_dialog = (
                f"{dialog.type}: {dialog.message}"
            )
            asyncio.create_task(dialog.accept())

        page.on("dialog", on_dialog)

    async def start(
        self,
        headless: bool = True,
        browser_type: str = "chromium",
        width: int = 1280,
        height: int = 800,
    ):

        async with self._get_lock():

            if self.started:
                return

            if browser_type not in {
                "chromium",
                "firefox",
                "webkit",
            }:
                raise ValueError(
                    "browser_type: chromium, firefox yoki webkit"
                )

            self.pw = await async_playwright().start()

            try:
                launcher = getattr(self.pw, browser_type)

                self.browser = await launcher.launch(
                    headless=headless,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                    ] if browser_type == "chromium" else None,
                )

                self.context = await self.browser.new_context(
                    viewport={
                        "width": width,
                        "height": height,
                    },
                    accept_downloads=True,
                )

                page = await self.context.new_page()

                self._attach(page)

                self.pages = [page]
                self.current = 0

            except Exception:
                await self._stop_unlocked()
                raise

    async def _stop_unlocked(self):

        try:
            if self.context:
                await self.context.close()
        except Exception:
            pass

        try:
            if self.browser and self.browser.is_connected():
                await self.browser.close()
        except Exception:
            pass

        try:
            if self.pw:
                await self.pw.stop()
        except Exception:
            pass

        self.pw = None
        self.browser = None
        self.context = None

        self.pages = []
        self.current = 0

        self.console_logs = []
        self.last_dialog = None

    async def stop(self):

        async with self._get_lock():
            await self._stop_unlocked()

    async def get_page(self) -> Page:

        if not self.started:
            await self.start()

        if not self.pages:
            page = await self.context.new_page()
            self._attach(page)
            self.pages = [page]
            self.current = 0

        self.current = min(
            max(self.current, 0),
            len(self.pages) - 1,
        )

        return self.pages[self.current]

    async def new_page(self) -> Page:

        if not self.started:
            await self.start()

        page = await self.context.new_page()

        self._attach(page)

        self.pages.append(page)
        self.current = len(self.pages) - 1

        return page


_browser = BrowserManager()


# ============================================================
# HELPERS
# ============================================================

def _timestamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def _ok(message: str):
    return f"OK: {message}"


def _error(exc: Exception):
    return f"ERROR: {type(exc).__name__}: {exc}"


def _filename(name: Optional[str], default: str):
    return Path(name or default).name


def _normalise_url(url: str):

    if not url.startswith(
        ("http://", "https://", "file://", "about:")
    ):
        return "https://" + url

    return url


# ============================================================
# 1. BROWSER LIFECYCLE
# ============================================================

@tool
async def start_browser(
    headless: bool = True,
    browser_type: str = "chromium",
    width: int = 1280,
    height: int = 800,
) -> str:
    """Start browser. Default headless=True for cloud servers."""

    try:
        await _browser.start(
            headless,
            browser_type,
            width,
            height,
        )

        return _ok(
            f"{browser_type} ishga tushdi: {width}x{height}"
        )

    except Exception as exc:
        return _error(exc)


@tool
async def close_browser() -> str:
    """Close browser and all tabs."""

    try:
        await _browser.stop()
        return _ok("Brauzer yopildi")

    except Exception as exc:
        return _error(exc)


# ============================================================
# 2. NAVIGATION
# ============================================================

@tool
async def goto_url(
    url: str,
    wait_until: str = "load",
) -> str:
    """Open URL."""

    try:
        page = await _browser.get_page()

        await page.goto(
            _normalise_url(url),
            wait_until=wait_until,
            timeout=60000,
        )

        return _ok(
            f"{page.url} | {await page.title()}"
        )

    except Exception as exc:
        return _error(exc)


@tool
async def go_back() -> str:
    """Go back."""

    try:
        page = await _browser.get_page()
        await page.go_back()
        return _ok(page.url)

    except Exception as exc:
        return _error(exc)


@tool
async def go_forward() -> str:
    """Go forward."""

    try:
        page = await _browser.get_page()
        await page.go_forward()
        return _ok(page.url)

    except Exception as exc:
        return _error(exc)


@tool
async def reload_page() -> str:
    """Reload page."""

    try:
        page = await _browser.get_page()
        await page.reload()
        return _ok(page.url)

    except Exception as exc:
        return _error(exc)


@tool
async def get_current_url() -> str:
    """Get current URL."""

    try:
        return (await _browser.get_page()).url

    except Exception as exc:
        return _error(exc)


@tool
async def get_page_title() -> str:
    """Get page title."""

    try:
        return await (await _browser.get_page()).title()

    except Exception as exc:
        return _error(exc)


# ============================================================
# 3. TABS
# ============================================================

@tool
async def new_tab(url: Optional[str] = None) -> str:
    """Open new tab."""

    try:
        page = await _browser.new_page()

        if url:
            await page.goto(
                _normalise_url(url),
                timeout=60000,
            )

        return _ok(
            f"Tab #{_browser.current}: {page.url}"
        )

    except Exception as exc:
        return _error(exc)


@tool
async def list_tabs() -> str:
    """List browser tabs."""

    try:
        if not _browser.started:
            return "Brauzer ishga tushmagan"

        result = []

        for index, page in enumerate(_browser.pages):

            mark = "*" if index == _browser.current else ""

            result.append(
                f"{mark}[{index}] {page.url} | {await page.title()}"
            )

        return "\n".join(result)

    except Exception as exc:
        return _error(exc)


@tool
async def switch_tab(index: int) -> str:
    """Switch browser tab."""

    try:
        if (
            not _browser.started
            or index < 0
            or index >= len(_browser.pages)
        ):
            return "ERROR: Tab index noto'g'ri"

        _browser.current = index

        await _browser.pages[index].bring_to_front()

        return _ok(f"Tab #{index}")

    except Exception as exc:
        return _error(exc)


@tool
async def close_tab(index: Optional[int] = None) -> str:
    """Close selected tab."""

    try:
        if not _browser.started:
            return "ERROR: Brauzer ishga tushmagan"

        index = (
            _browser.current
            if index is None
            else index
        )

        if index < 0 or index >= len(_browser.pages):
            return "ERROR: Tab index noto'g'ri"

        if len(_browser.pages) == 1:
            return "ERROR: Oxirgi tabni yopib bo'lmaydi"

        await _browser.pages[index].close()

        _browser.pages.pop(index)

        _browser.current = min(
            _browser.current,
            len(_browser.pages) - 1,
        )

        return _ok("Tab yopildi")

    except Exception as exc:
        return _error(exc)


# ============================================================
# 4. PAGE CONTENT
# ============================================================

@tool
async def get_page_text(max_chars: int = 8000) -> str:
    """Read visible page text."""

    try:
        text = await (
            await _browser.get_page()
        ).locator("body").inner_text()

        return text[:max_chars]

    except Exception as exc:
        return _error(exc)


@tool
async def get_page_html(
    selector: str = "html",
    max_chars: int = 10000,
) -> str:
    """Read page HTML."""

    try:
        page = await _browser.get_page()

        if selector == "html":
            html = await page.content()
        else:
            html = await page.locator(selector).inner_html()

        return html[:max_chars]

    except Exception as exc:
        return _error(exc)


@tool
async def get_element_text(selector: str) -> str:
    """Read element text."""

    try:
        return await (
            await _browser.get_page()
        ).locator(selector).inner_text(timeout=10000)

    except Exception as exc:
        return _error(exc)


@tool
async def get_element_attribute(
    selector: str,
    attribute: str,
) -> str:
    """Read element attribute."""

    try:
        value = await (
            await _browser.get_page()
        ).locator(selector).get_attribute(
            attribute,
            timeout=10000,
        )

        return str(value)

    except Exception as exc:
        return _error(exc)


@tool
async def get_all_links(max_items: int = 100) -> str:
    """Get page links."""

    try:
        links = await (
            await _browser.get_page()
        ).locator("a[href]").evaluate_all(
            """els => els.map(e => ({
                text: e.innerText.trim().slice(0, 80),
                href: e.href
            }))"""
        )

        return json.dumps(
            links[:max_items],
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return _error(exc)


@tool
async def get_interactive_elements(
    max_items: int = 60,
) -> str:
    """Get buttons, inputs, links and forms."""

    try:
        elements = await (
            await _browser.get_page()
        ).locator(
            "a, button, input, select, textarea, [role=button]"
        ).evaluate_all(
            """(els, limit) => els.slice(0, limit).map((e, i) => ({
                i,
                tag: e.tagName.toLowerCase(),
                id: e.id || null,
                name: e.getAttribute('name'),
                type: e.getAttribute('type'),
                text: (
                    e.innerText ||
                    e.value ||
                    e.placeholder ||
                    ''
                ).trim().slice(0, 60),
                href: e.getAttribute('href')
            }))""",
            max_items,
        )

        return json.dumps(
            elements,
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return _error(exc)


@tool
async def element_exists(selector: str) -> str:
    """Check whether element exists."""

    try:
        count = await (
            await _browser.get_page()
        ).locator(selector).count()

        return f"{count > 0} (count={count})"

    except Exception as exc:
        return _error(exc)


# ============================================================
# 5. MOUSE ACTIONS
# ============================================================

@tool
async def click_element(
    selector: str,
    button: str = "left",
    timeout_ms: int = 10000,
) -> str:
    """Click element."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).click(
            button=button,
            timeout=timeout_ms,
        )

        return _ok(f"Bosildi: {selector}")

    except Exception as exc:
        return _error(exc)


@tool
async def double_click_element(selector: str) -> str:
    """Double click element."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).dblclick(timeout=10000)

        return _ok("Double click bajarildi")

    except Exception as exc:
        return _error(exc)


@tool
async def click_by_coordinates(x: int, y: int) -> str:
    """Click using coordinates."""

    try:
        await (
            await _browser.get_page()
        ).mouse.click(x, y)

        return _ok(f"Click: {x}, {y}")

    except Exception as exc:
        return _error(exc)


@tool
async def hover_element(selector: str) -> str:
    """Hover over element."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).hover(timeout=10000)

        return _ok("Hover bajarildi")

    except Exception as exc:
        return _error(exc)


@tool
async def drag_and_drop(
    source_selector: str,
    target_selector: str,
) -> str:
    """Drag and drop."""

    try:
        page = await _browser.get_page()

        await page.locator(source_selector).drag_to(
            page.locator(target_selector)
        )

        return _ok("Drag and drop bajarildi")

    except Exception as exc:
        return _error(exc)


# ============================================================
# 6. KEYBOARD AND FORMS
# ============================================================

@tool
async def fill_input(selector: str, text: str) -> str:
    """Fill input."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).fill(text, timeout=10000)

        return _ok("Input to'ldirildi")

    except Exception as exc:
        return _error(exc)


@tool
async def type_text(
    selector: str,
    text: str,
    delay_ms: int = 50,
) -> str:
    """Type text character by character."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).press_sequentially(
            text,
            delay=delay_ms,
            timeout=10000,
        )

        return _ok("Matn yozildi")

    except Exception as exc:
        return _error(exc)


@tool
async def clear_input(selector: str) -> str:
    """Clear input."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).fill("")

        return _ok("Input tozalandi")

    except Exception as exc:
        return _error(exc)


@tool
async def press_key(
    key: str,
    selector: Optional[str] = None,
) -> str:
    """Press keyboard key."""

    try:
        page = await _browser.get_page()

        if selector:
            await page.locator(selector).press(key)
        else:
            await page.keyboard.press(key)

        return _ok(f"Tugma bosildi: {key}")

    except Exception as exc:
        return _error(exc)


@tool
async def select_dropdown_option(
    selector: str,
    value: str,
) -> str:
    """Select dropdown option."""

    try:
        page = await _browser.get_page()
        locator = page.locator(selector)

        try:
            await locator.select_option(
                value=value,
                timeout=5000,
            )
        except Exception:
            await locator.select_option(
                label=value,
                timeout=5000,
            )

        return _ok(f"Tanlandi: {value}")

    except Exception as exc:
        return _error(exc)


@tool
async def check_checkbox(
    selector: str,
    checked: bool = True,
) -> str:
    """Check or uncheck checkbox."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).set_checked(
            checked,
            timeout=10000,
        )

        return _ok(f"Checked: {checked}")

    except Exception as exc:
        return _error(exc)


@tool
async def upload_file(
    selector: str,
    file_path: str,
) -> str:
    """Upload local file."""

    try:
        path = Path(file_path).expanduser().resolve()

        if not path.is_file():
            return f"ERROR: Fayl topilmadi: {path}"

        await (
            await _browser.get_page()
        ).locator(selector).set_input_files(str(path))

        return _ok(f"Fayl yuklandi: {path}")

    except Exception as exc:
        return _error(exc)


@tool
async def submit_form(selector: str = "form") -> str:
    """Submit form."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).evaluate(
            "f => f.requestSubmit ? f.requestSubmit() : f.submit()"
        )

        return _ok("Forma yuborildi")

    except Exception as exc:
        return _error(exc)


# ============================================================
# 7. SCROLL AND WAIT
# ============================================================

@tool
async def scroll_page(
    direction: str = "down",
    pixels: int = 600,
) -> str:
    """Scroll page."""

    try:
        page = await _browser.get_page()

        if direction == "top":
            await page.evaluate("window.scrollTo(0, 0)")

        elif direction == "bottom":
            await page.evaluate(
                "window.scrollTo(0, document.body.scrollHeight)"
            )

        elif direction in {"up", "down"}:
            await page.mouse.wheel(
                0,
                pixels if direction == "down" else -pixels,
            )

        else:
            return "ERROR: down, up, top yoki bottom"

        await asyncio.sleep(0.3)

        return _ok(f"Scroll: {direction}")

    except Exception as exc:
        return _error(exc)


@tool
async def scroll_to_element(selector: str) -> str:
    """Scroll element into view."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).first.scroll_into_view_if_needed(
            timeout=10000
        )

        return _ok("Element ko'rinishga keltirildi")

    except Exception as exc:
        return _error(exc)


@tool
async def wait_for_selector(
    selector: str,
    state: str = "visible",
    timeout_ms: int = 15000,
) -> str:
    """Wait for element state."""

    try:
        await (
            await _browser.get_page()
        ).locator(selector).wait_for(
            state=state,
            timeout=timeout_ms,
        )

        return _ok(f"{selector}: {state}")

    except Exception as exc:
        return _error(exc)


@tool
async def wait_for_seconds(seconds: float = 1.0) -> str:
    """Wait for seconds."""

    try:
        seconds = max(0, min(float(seconds), 60))

        await asyncio.sleep(seconds)

        return _ok(f"{seconds} sekund kutildi")

    except Exception as exc:
        return _error(exc)


@tool
async def wait_for_load_state(
    state: str = "networkidle",
) -> str:
    """Wait for page loading."""

    try:
        await (
            await _browser.get_page()
        ).wait_for_load_state(
            state,
            timeout=30000,
        )

        return _ok(state)

    except Exception as exc:
        return _error(exc)


# ============================================================
# 8. SCREENSHOTS
# ============================================================

@tool
async def take_screenshot(
    filename: Optional[str] = None,
    full_page: bool = False,
) -> str:
    """Take screenshot."""

    try:
        name = _filename(
            filename,
            f"screenshot_{_timestamp()}.png",
        )

        if not name.lower().endswith(
            (".png", ".jpg", ".jpeg")
        ):
            name += ".png"

        path = SCREENSHOT_DIR / name

        await (
            await _browser.get_page()
        ).screenshot(
            path=str(path),
            full_page=full_page,
        )

        return _ok(f"Screenshot: {path}")

    except Exception as exc:
        return _error(exc)


@tool
async def take_fullpage_screenshot(
    filename: Optional[str] = None,
) -> str:
    """Take full page screenshot."""

    return await take_screenshot.ainvoke({
        "filename": filename,
        "full_page": True,
    })


@tool
async def take_element_screenshot(
    selector: str,
    filename: Optional[str] = None,
) -> str:
    """Take screenshot of element."""

    try:
        name = _filename(
            filename,
            f"element_{_timestamp()}.png",
        )

        path = SCREENSHOT_DIR / name

        await (
            await _browser.get_page()
        ).locator(selector).first.screenshot(
            path=str(path),
            timeout=10000,
        )

        return _ok(f"Screenshot: {path}")

    except Exception as exc:
        return _error(exc)


@tool
async def take_screenshot_base64(
    full_page: bool = False,
) -> str:
    """Return screenshot as base64."""

    try:
        data = await (
            await _browser.get_page()
        ).screenshot(full_page=full_page)

        return base64.b64encode(data).decode("ascii")

    except Exception as exc:
        return _error(exc)


@tool
async def screenshot_area(
    x: int,
    y: int,
    width: int,
    height: int,
    filename: Optional[str] = None,
) -> str:
    """Take screenshot of selected area."""

    try:
        name = _filename(
            filename,
            f"area_{_timestamp()}.png",
        )

        path = SCREENSHOT_DIR / name

        await (
            await _browser.get_page()
        ).screenshot(
            path=str(path),
            clip={
                "x": x,
                "y": y,
                "width": width,
                "height": height,
            },
        )

        return _ok(f"Screenshot: {path}")

    except Exception as exc:
        return _error(exc)


# ============================================================
# 9. IMAGES AND DOWNLOADS
# ============================================================

@tool
async def get_all_images(max_items: int = 50) -> str:
    """Get page images."""

    try:
        images = await (
            await _browser.get_page()
        ).locator("img").evaluate_all(
            """els => els.map(e => ({
                src: e.currentSrc || e.src,
                alt: e.alt,
                width: e.naturalWidth,
                height: e.naturalHeight
            }))"""
        )

        return json.dumps(
            images[:max_items],
            ensure_ascii=False,
            indent=2,
        )

    except Exception as exc:
        return _error(exc)


@tool
async def download_image(
    url: str,
    filename: Optional[str] = None,
) -> str:
    """Download image."""

    try:
        if not _browser.started:
            await _browser.start()

        response = await _browser.context.request.get(
            url,
            timeout=60000,
        )

        if not response.ok:
            return f"ERROR: HTTP {response.status}"

        ext = Path(urlparse(url).path).suffix or ".png"

        name = _filename(
            filename,
            f"image_{_timestamp()}{ext}",
        )

        path = DOWNLOAD_DIR / name

        path.write_bytes(await response.body())

        return _ok(f"Rasm saqlandi: {path}")

    except Exception as exc:
        return _error(exc)


@tool
async def download_all_images(
    max_items: int = 20,
) -> str:
    """Download all page images."""

    try:
        page = await _browser.get_page()

        urls = await page.locator("img").evaluate_all(
            "els => els.map(e => e.currentSrc || e.src).filter(Boolean)"
        )

        saved = []

        for index, url in enumerate(urls[:max_items]):

            if not url.startswith(("http://", "https://")):
                continue

            response = await _browser.context.request.get(
                url,
                timeout=60000,
            )

            if response.ok:

                ext = Path(urlparse(url).path).suffix or ".png"

                path = DOWNLOAD_DIR / (
                    f"image_{_timestamp()}_{index}{ext}"
                )

                path.write_bytes(await response.body())

                saved.append(str(path))

        return _ok(
            f"{len(saved)} ta rasm saqlandi:\n"
            + "\n".join(saved)
        )

    except Exception as exc:
        return _error(exc)


@tool
async def save_page_as_pdf(
    filename: Optional[str] = None,
) -> str:
    """Save current page as PDF."""

    try:
        name = _filename(
            filename,
            f"page_{_timestamp()}.pdf",
        )

        path = DOWNLOAD_DIR / name

        await (
            await _browser.get_page()
        ).pdf(path=str(path))

        return _ok(f"PDF saqlandi: {path}")

    except Exception as exc:
        return _error(exc)


@tool
async def download_file_by_click(
    selector: str,
) -> str:
    """Download file by clicking element."""

    try:
        page = await _browser.get_page()

        async with page.expect_download(
            timeout=60000
        ) as download_info:

            await page.locator(selector).click()

        download = await download_info.value

        name = _filename(
            download.suggested_filename,
            f"download_{_timestamp()}",
        )

        path = DOWNLOAD_DIR / name

        await download.save_as(str(path))

        return _ok(f"Fayl saqlandi: {path}")

    except Exception as exc:
        return _error(exc)


# ============================================================
# 10. JAVASCRIPT, COOKIES AND STORAGE
# ============================================================

@tool
async def evaluate_javascript(script: str) -> str:
    """Execute JavaScript on current page."""

    try:
        result = await (
            await _browser.get_page()
        ).evaluate(script)

        return json.dumps(
            result,
            ensure_ascii=False,
            default=str,
        )[:8000]

    except Exception as exc:
        return _error(exc)


@tool
async def get_cookies() -> str:
    """Get browser cookies."""

    try:
        if not _browser.started:
            await _browser.start()

        cookies = await _browser.context.cookies()

        return json.dumps(
            cookies,
            ensure_ascii=False,
            indent=2,
        )[:8000]

    except Exception as exc:
        return _error(exc)


@tool
async def set_cookie(
    name: str,
    value: str,
    domain: str,
    path: str = "/",
) -> str:
    """Add browser cookie."""

    try:
        if not _browser.started:
            await _browser.start()

        await _browser.context.add_cookies([
            {
                "name": name,
                "value": value,
                "domain": domain,
                "path": path,
            }
        ])

        return _ok(f"Cookie qo'shildi: {name}")

    except Exception as exc:
        return _error(exc)


@tool
async def clear_cookies() -> str:
    """Clear browser cookies."""

    try:
        if not _browser.started:
            await _browser.start()

        await _browser.context.clear_cookies()

        return _ok("Cookie tozalandi")

    except Exception as exc:
        return _error(exc)


@tool
async def get_local_storage() -> str:
    """Get localStorage."""

    try:
        data = await (
            await _browser.get_page()
        ).evaluate(
            "() => Object.assign({}, window.localStorage)"
        )

        return json.dumps(
            data,
            ensure_ascii=False,
        )[:8000]

    except Exception as exc:
        return _error(exc)


@tool
async def get_console_logs(
    clear: bool = True,
) -> str:
    """Get browser console logs."""

    logs = "\n".join(
        _browser.console_logs[-100:]
    ) or "(bo'sh)"

    if clear:
        _browser.console_logs.clear()

    return logs


@tool
async def get_last_dialog() -> str:
    """Get last browser dialog."""

    return _browser.last_dialog or "(dialog bo'lmagan)"


# ============================================================
# 11. VIEWPORT
# ============================================================

@tool
async def set_viewport_size(
    width: int,
    height: int,
) -> str:
    """Change browser viewport."""

    try:
        await (
            await _browser.get_page()
        ).set_viewport_size({
            "width": width,
            "height": height,
        })

        return _ok(f"{width}x{height}")

    except Exception as exc:
        return _error(exc)


# ============================================================
# ALL BROWSER TOOLS
# ============================================================

BRAUZER_TOOLS = [
    start_browser,
    close_browser,

    goto_url,
    go_back,
    go_forward,
    reload_page,
    get_current_url,
    get_page_title,

    new_tab,
    list_tabs,
    switch_tab,
    close_tab,

    get_page_text,
    get_page_html,
    get_element_text,
    get_element_attribute,
    get_all_links,
    get_interactive_elements,
    element_exists,

    click_element,
    double_click_element,
    click_by_coordinates,
    hover_element,
    drag_and_drop,

    fill_input,
    type_text,
    clear_input,
    press_key,
    select_dropdown_option,
    check_checkbox,
    upload_file,
    submit_form,

    scroll_page,
    scroll_to_element,
    wait_for_selector,
    wait_for_seconds,
    wait_for_load_state,

    take_screenshot,
    take_fullpage_screenshot,
    take_element_screenshot,
    take_screenshot_base64,
    screenshot_area,

    get_all_images,
    download_image,
    download_all_images,
    save_page_as_pdf,
    download_file_by_click,

    evaluate_javascript,
    get_cookies,
    set_cookie,
    clear_cookies,
    get_local_storage,
    get_console_logs,
    get_last_dialog,

    set_viewport_size,
]


if __name__ == "__main__":

    print(
        f"Jami browser tools: {len(BRAUZER_TOOLS)}"
    )

    for browser_tool in BRAUZER_TOOLS:
        print("-", browser_tool.name)
