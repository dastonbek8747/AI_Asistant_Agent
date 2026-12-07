"""
Async Playwright browser tools for LangChain / LangGraph.

Install:
    uv add langchain-core playwright
    uv run playwright install chromium

All tools in this module are asynchronous and share ONE Playwright instance,
browser, context and event loop. Do not mix these tools with another
PlayWrightBrowserToolkit instance.
"""
import asyncio
import base64
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from langchain_core.tools import tool
from playwright.async_api import async_playwright, Browser, BrowserContext, Page

BASE_DIR = Path(__file__).resolve().parents[1] / "static"
SCREENSHOT_DIR = BASE_DIR / "screenshots"
DOWNLOAD_DIR = BASE_DIR / "downloads"
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


class _Browser:
    """One async Playwright lifecycle, owned by the agent's event loop."""

    def __init__(self):
        self.pw = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.pages: list[Page] = []
        self.current = 0
        self.console_logs: list[str] = []
        self.last_dialog: Optional[str] = None
        self._lock: Optional[asyncio.Lock] = None

    def _get_lock(self) -> asyncio.Lock:
        # Created lazily inside the running event loop.
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    @property
    def started(self) -> bool:
        return self.browser is not None and self.browser.is_connected()

    def _attach(self, page: Page) -> None:
        page.on(
            "console",
            lambda msg: self.console_logs.append(f"[{msg.type}] {msg.text}"),
        )

        def on_dialog(dialog):
            self.last_dialog = f"{dialog.type}: {dialog.message}"
            # Playwright event callbacks are synchronous event handlers;
            # schedule the async accept operation on the current loop.
            asyncio.create_task(dialog.accept())

        page.on("dialog", on_dialog)

    async def start(
            self,
            headless: bool = False,
            browser_type: str = "chromium",
            width: int = 1280,
            height: int = 800,
    ) -> None:
        async with self._get_lock():
            if self.started:
                return

            if browser_type not in {"chromium", "firefox", "webkit"}:
                raise ValueError("browser_type chromium, firefox yoki webkit bo'lishi kerak")

            self.pw = await async_playwright().start()
            try:
                launcher = getattr(self.pw, browser_type)
                self.browser = await launcher.launch(headless=headless)
                self.context = await self.browser.new_context(
                    viewport={"width": width, "height": height},
                    accept_downloads=True,
                )
                page = await self.context.new_page()
                self._attach(page)
                self.pages = [page]
                self.current = 0
            except Exception:
                await self._stop_unlocked()
                raise

    async def _stop_unlocked(self) -> None:
        try:
            if self.context is not None:
                await self.context.close()
        finally:
            try:
                if self.browser is not None and self.browser.is_connected():
                    await self.browser.close()
            finally:
                if self.pw is not None:
                    await self.pw.stop()
                self.pw = None
                self.browser = None
                self.context = None
                self.pages = []
                self.current = 0
                self.console_logs = []
                self.last_dialog = None

    async def stop(self) -> None:
        async with self._get_lock():
            await self._stop_unlocked()

    async def get_page(self) -> Page:
        if not self.started:
            await self.start()
        if not self.pages:
            assert self.context is not None
            page = await self.context.new_page()
            self._attach(page)
            self.pages = [page]
            self.current = 0
        self.current = min(max(self.current, 0), len(self.pages) - 1)
        return self.pages[self.current]

    async def new_page(self) -> Page:
        if not self.started:
            await self.start()
        assert self.context is not None
        page = await self.context.new_page()
        self._attach(page)
        self.pages.append(page)
        self.current = len(self.pages) - 1
        return page


_b = _Browser()


def _ts() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


def _ok(message: str) -> str:
    return f"OK: {message}"


def _err(error: Exception) -> str:
    return f"ERROR: {type(error).__name__}: {error}"


def _safe_filename(filename: str) -> str:
    # Prevent path traversal when the model supplies a filename.
    return Path(filename).name


def _normalise_url(url: str) -> str:
    if not url.startswith(("http://", "https://", "file://", "about:")):
        return "https://" + url
    return url


# ----------------------------------------------------------------------
# 1. Browser lifecycle
# ----------------------------------------------------------------------
@tool
async def start_browser(
        headless: bool = False,
        browser_type: str = "chromium",
        width: int = 1280,
        height: int = 800,
) -> str:
    """Start browser. browser_type: chromium | firefox | webkit."""
    try:
        await _b.start(headless, browser_type, width, height)
        return _ok(f"{browser_type} ishga tushdi (headless={headless}, {width}x{height})")
    except Exception as e:
        return _err(e)


@tool
async def close_browser() -> str:
    """Close browser and all tabs."""
    try:
        await _b.stop()
        return _ok("Brauzer yopildi")
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 2. Navigation
# ----------------------------------------------------------------------
@tool
async def goto_url(url: str, wait_until: str = "load") -> str:
    """Navigate to URL. wait_until: load | domcontentloaded | networkidle | commit."""
    try:
        page = await _b.get_page()
        await page.goto(_normalise_url(url), wait_until=wait_until, timeout=60000)
        return _ok(f"{page.url} | title={await page.title()}")
    except Exception as e:
        return _err(e)


@tool
async def go_back() -> str:
    """Go back in browser history."""
    try:
        page = await _b.get_page()
        await page.go_back()
        return _ok(page.url)
    except Exception as e:
        return _err(e)


@tool
async def go_forward() -> str:
    """Go forward in browser history."""
    try:
        page = await _b.get_page()
        await page.go_forward()
        return _ok(page.url)
    except Exception as e:
        return _err(e)


@tool
async def reload_page() -> str:
    """Reload current page."""
    try:
        page = await _b.get_page()
        await page.reload()
        return _ok(page.url)
    except Exception as e:
        return _err(e)


@tool
async def get_current_url() -> str:
    """Return current page URL."""
    try:
        return (await _b.get_page()).url
    except Exception as e:
        return _err(e)


@tool
async def get_page_title() -> str:
    """Return current page title."""
    try:
        return await (await _b.get_page()).title()
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 3. Tabs
# ----------------------------------------------------------------------
@tool
async def new_tab(url: Optional[str] = None) -> str:
    """Open a new tab, optionally navigating to URL."""
    try:
        page = await _b.new_page()
        if url:
            await page.goto(_normalise_url(url), timeout=60000)
        return _ok(f"tab #{_b.current} ochildi: {page.url}")
    except Exception as e:
        return _err(e)


@tool
async def list_tabs() -> str:
    """List tabs with index, URL and title."""
    try:
        if not _b.started:
            return "Brauzer ishga tushmagan"
        rows = []
        for i, page in enumerate(_b.pages):
            mark = "*" if i == _b.current else " "
            rows.append(f"{mark} [{i}] {page.url} | {await page.title()}")
        return "\n".join(rows)
    except Exception as e:
        return _err(e)


@tool
async def switch_tab(index: int) -> str:
    """Switch to tab by index."""
    try:
        if not _b.started or index < 0 or index >= len(_b.pages):
            return f"ERROR: index 0..{len(_b.pages) - 1} oralig'ida bo'lishi kerak"
        _b.current = index
        await (await _b.get_page()).bring_to_front()
        return _ok(f"tab #{index}: {_b.pages[index].url}")
    except Exception as e:
        return _err(e)


@tool
async def close_tab(index: Optional[int] = None) -> str:
    """Close selected tab; defaults to current tab."""
    try:
        if not _b.started:
            return "ERROR: Brauzer ishga tushmagan"
        i = _b.current if index is None else index
        if i < 0 or i >= len(_b.pages):
            return "ERROR: Bunday tab index mavjud emas"
        if len(_b.pages) == 1:
            return "ERROR: Oxirgi tabni yopib bo'lmaydi, close_browser ishlating"
        await _b.pages[i].close()
        _b.pages.pop(i)
        _b.current = min(_b.current, len(_b.pages) - 1)
        return _ok(f"tab yopildi, joriy tab #{_b.current}")
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 4. Read page content
# ----------------------------------------------------------------------
@tool
async def get_page_text(max_chars: int = 8000) -> str:
    """Return visible page text, limited by max_chars."""
    try:
        text = await (await _b.get_page()).locator("body").inner_text()
        return text[:max_chars] + ("\n...[qisqartirildi]" if len(text) > max_chars else "")
    except Exception as e:
        return _err(e)


@tool
async def get_page_html(selector: str = "html", max_chars: int = 10000) -> str:
    """Return HTML for selector or whole page."""
    try:
        page = await _b.get_page()
        html = await page.locator(selector).inner_html() if selector != "html" else await page.content()
        return html[:max_chars] + ("\n...[qisqartirildi]" if len(html) > max_chars else "")
    except Exception as e:
        return _err(e)


@tool
async def get_element_text(selector: str) -> str:
    """Return text for a CSS/XPath selector."""
    try:
        return await (await _b.get_page()).locator(selector).inner_text(timeout=10000)
    except Exception as e:
        return _err(e)


@tool
async def get_element_attribute(selector: str, attribute: str) -> str:
    """Return an element attribute such as href, src, value or class."""
    try:
        value = await (await _b.get_page()).locator(selector).get_attribute(attribute, timeout=10000)
        return str(value)
    except Exception as e:
        return _err(e)


@tool
async def get_all_links(max_items: int = 100) -> str:
    """Return page links as JSON."""
    try:
        links = await (await _b.get_page()).locator("a[href]").evaluate_all(
            "els => els.map(e => ({text: e.innerText.trim().slice(0,80), href: e.href}))"
        )
        return json.dumps(links[:max_items], ensure_ascii=False, indent=1)
    except Exception as e:
        return _err(e)


@tool
async def get_interactive_elements(max_items: int = 60) -> str:
    """List buttons, inputs, links, selects and textareas."""
    try:
        elements = await (await _b.get_page()).locator(
            "a, button, input, select, textarea, [role=button]"
        ).evaluate_all(
            """(els, limit) => els.slice(0, limit).map((e, i) => ({
                i, tag: e.tagName.toLowerCase(), id: e.id || null,
                name: e.getAttribute('name'), type: e.getAttribute('type'),
                text: (e.innerText || e.value || e.placeholder || '').trim().slice(0, 60),
                href: e.getAttribute('href')
            }))""",
            max_items,
        )
        return json.dumps(elements, ensure_ascii=False, indent=1)
    except Exception as e:
        return _err(e)


@tool
async def element_exists(selector: str) -> str:
    """Return whether selector exists and its count."""
    try:
        count = await (await _b.get_page()).locator(selector).count()
        return f"{count > 0} (count={count})"
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 5. Mouse actions
# ----------------------------------------------------------------------
@tool
async def click_element(selector: str, button: str = "left", timeout_ms: int = 10000) -> str:
    """Click element. button: left | right | middle."""
    try:
        await (await _b.get_page()).locator(selector).click(button=button, timeout=timeout_ms)
        return _ok(f"bosildi: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def double_click_element(selector: str) -> str:
    """Double-click an element."""
    try:
        await (await _b.get_page()).locator(selector).dblclick(timeout=10000)
        return _ok(f"double click: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def click_by_coordinates(x: int, y: int) -> str:
    """Click at viewport coordinates."""
    try:
        await (await _b.get_page()).mouse.click(x, y)
        return _ok(f"click ({x},{y})")
    except Exception as e:
        return _err(e)


@tool
async def hover_element(selector: str) -> str:
    """Hover over an element."""
    try:
        await (await _b.get_page()).locator(selector).hover(timeout=10000)
        return _ok(f"hover: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def drag_and_drop(source_selector: str, target_selector: str) -> str:
    """Drag one element onto another."""
    try:
        await (await _b.get_page()).locator(source_selector).drag_to(
            (await _b.get_page()).locator(target_selector)
        )
        return _ok("drag & drop bajarildi")
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 6. Keyboard and forms
# ----------------------------------------------------------------------
@tool
async def fill_input(selector: str, text: str) -> str:
    """Clear and fill an input."""
    try:
        await (await _b.get_page()).locator(selector).fill(text, timeout=10000)
        return _ok(f"yozildi: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def type_text(selector: str, text: str, delay_ms: int = 50) -> str:
    """Type text character by character."""
    try:
        await (await _b.get_page()).locator(selector).press_sequentially(
            text, delay=delay_ms, timeout=10000
        )
        return _ok(f"terildi: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def clear_input(selector: str) -> str:
    """Clear an input."""
    try:
        await (await _b.get_page()).locator(selector).fill("")
        return _ok(f"tozalandi: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def press_key(key: str, selector: Optional[str] = None) -> str:
    """Press a keyboard key, optionally on a selector."""
    try:
        page = await _b.get_page()
        if selector:
            await page.locator(selector).press(key)
        else:
            await page.keyboard.press(key)
        return _ok(f"tugma: {key}")
    except Exception as e:
        return _err(e)


@tool
async def select_dropdown_option(selector: str, value: str) -> str:
    """Select a native select option by value or label."""
    try:
        page = await _b.get_page()
        try:
            await page.locator(selector).select_option(value=value, timeout=5000)
        except Exception:
            await page.locator(selector).select_option(label=value, timeout=5000)
        return _ok(f"tanlandi: {value}")
    except Exception as e:
        return _err(e)


@tool
async def check_checkbox(selector: str, checked: bool = True) -> str:
    """Check or uncheck a checkbox/radio."""
    try:
        await (await _b.get_page()).locator(selector).set_checked(checked, timeout=10000)
        return _ok(f"{selector} checked={checked}")
    except Exception as e:
        return _err(e)


@tool
async def upload_file(selector: str, file_path: str) -> str:
    """Upload a local file through input[type=file]."""
    try:
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            return f"ERROR: Fayl topilmadi: {path}"
        await (await _b.get_page()).locator(selector).set_input_files(str(path))
        return _ok(f"yuklandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def submit_form(selector: str = "form") -> str:
    """Submit a form."""
    try:
        await (await _b.get_page()).locator(selector).evaluate(
            "f => f.requestSubmit ? f.requestSubmit() : f.submit()"
        )
        return _ok("forma yuborildi")
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 7. Scroll and waits
# ----------------------------------------------------------------------
@tool
async def scroll_page(direction: str = "down", pixels: int = 600) -> str:
    """Scroll page: down | up | top | bottom."""
    try:
        page = await _b.get_page()
        if direction == "top":
            await page.evaluate("window.scrollTo(0, 0)")
        elif direction == "bottom":
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        elif direction in {"up", "down"}:
            await page.mouse.wheel(0, pixels if direction == "down" else -pixels)
        else:
            return "ERROR: direction down, up, top yoki bottom bo'lishi kerak"
        await asyncio.sleep(0.3)
        return _ok(f"scroll {direction}")
    except Exception as e:
        return _err(e)


@tool
async def scroll_to_element(selector: str) -> str:
    """Scroll an element into view."""
    try:
        await (await _b.get_page()).locator(selector).first.scroll_into_view_if_needed(timeout=10000)
        return _ok(f"scroll: {selector}")
    except Exception as e:
        return _err(e)


@tool
async def wait_for_selector(selector: str, state: str = "visible", timeout_ms: int = 15000) -> str:
    """Wait for selector state: attached | detached | visible | hidden."""
    try:
        await (await _b.get_page()).locator(selector).wait_for(state=state, timeout=timeout_ms)
        return _ok(f"{selector} -> {state}")
    except Exception as e:
        return _err(e)


@tool
async def wait_for_seconds(seconds: float = 1.0) -> str:
    """Wait for a number of seconds."""
    try:
        seconds = max(0.0, min(float(seconds), 60.0))
        await asyncio.sleep(seconds)
        return _ok(f"{seconds}s kutildi")
    except Exception as e:
        return _err(e)


@tool
async def wait_for_load_state(state: str = "networkidle") -> str:
    """Wait for page load state: load | domcontentloaded | networkidle."""
    try:
        await (await _b.get_page()).wait_for_load_state(state, timeout=30000)
        return _ok(state)
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 8. Screenshots, images and downloads
# ----------------------------------------------------------------------
@tool
async def take_screenshot(filename: Optional[str] = None, full_page: bool = False) -> str:
    """Save current viewport or full-page screenshot as PNG."""
    try:
        name = _safe_filename(filename or f"screenshot_{_ts()}.png")
        if not name.lower().endswith((".png", ".jpg", ".jpeg")):
            name += ".png"
        path = SCREENSHOT_DIR / name
        await (await _b.get_page()).screenshot(path=str(path), full_page=full_page)
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def take_fullpage_screenshot(filename: Optional[str] = None) -> str:
    """Save a full-page screenshot."""
    try:
        name = _safe_filename(filename or f"fullpage_{_ts()}.png")
        path = SCREENSHOT_DIR / name
        await (await _b.get_page()).screenshot(path=str(path), full_page=True)
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def take_element_screenshot(selector: str, filename: Optional[str] = None) -> str:
    """Save screenshot of one element."""
    try:
        name = _safe_filename(filename or f"element_{_ts()}.png")
        path = SCREENSHOT_DIR / name
        await (await _b.get_page()).locator(selector).first.screenshot(path=str(path), timeout=10000)
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def take_screenshot_base64(full_page: bool = False) -> str:
    """Return screenshot encoded as base64 PNG."""
    try:
        data = await (await _b.get_page()).screenshot(full_page=full_page)
        return base64.b64encode(data).decode("ascii")
    except Exception as e:
        return _err(e)


@tool
async def screenshot_area(
        x: int, y: int, width: int, height: int, filename: Optional[str] = None
) -> str:
    """Save a clipped screenshot region."""
    try:
        name = _safe_filename(filename or f"area_{_ts()}.png")
        path = SCREENSHOT_DIR / name
        await (await _b.get_page()).screenshot(
            path=str(path),
            clip={"x": x, "y": y, "width": width, "height": height},
        )
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def get_all_images(max_items: int = 50) -> str:
    """Return image src, alt text and dimensions."""
    try:
        images = await (await _b.get_page()).locator("img").evaluate_all(
            """els => els.map(e => ({
                src: e.currentSrc || e.src, alt: e.alt,
                w: e.naturalWidth, h: e.naturalHeight
            }))"""
        )
        return json.dumps(images[:max_items], ensure_ascii=False, indent=1)
    except Exception as e:
        return _err(e)


@tool
async def download_image(url: str, filename: Optional[str] = None) -> str:
    """Download an image URL using the browser context request session."""
    try:
        if not _b.started:
            await _b.start()
        assert _b.context is not None
        response = await _b.context.request.get(url, timeout=60000)
        if not response.ok:
            return f"ERROR: HTTP {response.status}"
        ext = Path(urlparse(url).path).suffix or ".png"
        name = _safe_filename(filename or f"image_{_ts()}{ext}")
        path = DOWNLOAD_DIR / name
        path.write_bytes(await response.body())
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def download_all_images(max_items: int = 20) -> str:
    """Download page images into downloads/."""
    try:
        page = await _b.get_page()
        urls = await page.locator("img").evaluate_all(
            "els => els.map(e => e.currentSrc || e.src).filter(Boolean)"
        )
        saved = []
        assert _b.context is not None
        for i, url in enumerate(urls[:max_items]):
            if not url.startswith(("http://", "https://")):
                continue
            response = await _b.context.request.get(url, timeout=60000)
            if response.ok:
                ext = Path(urlparse(url).path).suffix or ".png"
                path = DOWNLOAD_DIR / f"img_{_ts()}_{i}{ext}"
                path.write_bytes(await response.body())
                saved.append(str(path))
        return _ok(f"{len(saved)} ta rasm saqlandi:\n" + "\n".join(saved))
    except Exception as e:
        return _err(e)


@tool
async def save_page_as_pdf(filename: Optional[str] = None) -> str:
    """Save page as PDF (Chromium only; use headless mode)."""
    try:
        name = _safe_filename(filename or f"page_{_ts()}.pdf")
        path = DOWNLOAD_DIR / name
        await (await _b.get_page()).pdf(path=str(path))
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


@tool
async def download_file_by_click(selector: str) -> str:
    """Click a download link/button and save the downloaded file."""
    try:
        page = await _b.get_page()
        async with page.expect_download(timeout=60000) as download_info:
            await page.locator(selector).click()
        download = await download_info.value
        name = _safe_filename(download.suggested_filename)
        path = DOWNLOAD_DIR / name
        await download.save_as(str(path))
        return _ok(f"saqlandi: {path}")
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# 9. JavaScript, cookies, storage and console
# ----------------------------------------------------------------------
@tool
async def evaluate_javascript(script: str) -> str:
    """Evaluate JavaScript in the current page."""
    try:
        result = await (await _b.get_page()).evaluate(script)
        return json.dumps(result, ensure_ascii=False, default=str)[:8000]
    except Exception as e:
        return _err(e)


@tool
async def get_cookies() -> str:
    """Return all cookies in current browser context."""
    try:
        if not _b.started:
            await _b.start()
        assert _b.context is not None
        return json.dumps(await _b.context.cookies(), ensure_ascii=False, indent=1)[:8000]
    except Exception as e:
        return _err(e)


@tool
async def set_cookie(name: str, value: str, domain: str, path: str = "/") -> str:
    """Add a cookie to the browser context."""
    try:
        if not _b.started:
            await _b.start()
        assert _b.context is not None
        await _b.context.add_cookies(
            [{"name": name, "value": value, "domain": domain, "path": path}]
        )
        return _ok(f"cookie qo'shildi: {name}")
    except Exception as e:
        return _err(e)


@tool
async def clear_cookies() -> str:
    """Clear all cookies."""
    try:
        if not _b.started:
            await _b.start()
        assert _b.context is not None
        await _b.context.clear_cookies()
        return _ok("cookie'lar tozalandi")
    except Exception as e:
        return _err(e)


@tool
async def get_local_storage() -> str:
    """Return localStorage data for current page."""
    try:
        data = await (await _b.get_page()).evaluate(
            "() => Object.assign({}, window.localStorage)"
        )
        return json.dumps(data, ensure_ascii=False)[:8000]
    except Exception as e:
        return _err(e)


@tool
async def get_console_logs(clear: bool = True) -> str:
    """Return recent browser console logs."""
    logs = "\n".join(_b.console_logs[-100:]) or "(bo'sh)"
    if clear:
        _b.console_logs.clear()
    return logs


@tool
async def get_last_dialog() -> str:
    """Return last browser dialog information."""
    return _b.last_dialog or "(dialog bo'lmagan)"


# ----------------------------------------------------------------------
# 10. Viewport
# ----------------------------------------------------------------------
@tool
async def set_viewport_size(width: int, height: int) -> str:
    """Change browser viewport dimensions."""
    try:
        await (await _b.get_page()).set_viewport_size(
            {"width": width, "height": height}
        )
        return _ok(f"{width}x{height}")
    except Exception as e:
        return _err(e)


# ----------------------------------------------------------------------
# Tool list
# ----------------------------------------------------------------------
BRAUZER_TOOLS = [
    start_browser, close_browser,
    goto_url, go_back, go_forward, reload_page, get_current_url, get_page_title,
    new_tab, list_tabs, switch_tab, close_tab,
    get_page_text, get_page_html, get_element_text, get_element_attribute,
    get_all_links, get_interactive_elements, element_exists,
    click_element, double_click_element, click_by_coordinates, hover_element, drag_and_drop,
    fill_input, type_text, clear_input, press_key, select_dropdown_option,
    check_checkbox, upload_file, submit_form,
    scroll_page, scroll_to_element, wait_for_selector, wait_for_seconds, wait_for_load_state,
    take_screenshot, take_fullpage_screenshot, take_element_screenshot,
    take_screenshot_base64, screenshot_area, get_all_images, download_image,
    download_all_images, save_page_as_pdf, download_file_by_click,
    evaluate_javascript, get_cookies, set_cookie, clear_cookies,
    get_local_storage, get_console_logs, get_last_dialog,
    set_viewport_size,
]

if __name__ == "__main__":
    print(f"Jami async tool: {len(BRAUZER_TOOLS)}")
    for browser_tool in BRAUZER_TOOLS:
        print("-", browser_tool.name)
