"""Управление активной вкладкой YouTube Shorts через Playwright."""

from pathlib import Path
from queue import Queue, Empty, Full
from threading import Thread, Event
from time import monotonic
from urllib.parse import urlparse
import re

# Калибровка может работать даже без установленного Playwright.
try:
    from playwright.sync_api import sync_playwright, Error
except ImportError:
    sync_playwright, Error = None, RuntimeError

ROOT = Path(__file__).parent
# Селекторы HTML-элементов и варианты подписей кнопок на двух языках.
ACTIVE = "ytd-reel-video-renderer[is-active]:visible"
PANEL = 'ytd-engagement-panel-section-list-renderer[target-id="engagement-panel-comments-section"]:not([visibility="ENGAGEMENT_PANEL_VISIBILITY_HIDDEN"]):visible'
LIKE = re.compile(
    r'^(like\b|i like\b|нравится\b|мне нравится\b|поставить отметку [«"]?нравится)', re.I
)
COMMENTS = re.compile(r"comment|коммент", re.I)
CLOSE = re.compile(r"^(close|закрыть)", re.I)


def is_shorts(url):
    """Проверяет, что адрес относится именно к YouTube Shorts."""
    u = urlparse(url)
    return (
        u.scheme == "https"
        and u.hostname in ("www.youtube.com", "youtube.com")
        and (u.path == "/shorts" or u.path.startswith("/shorts/"))
    )


def unique(locator):
    """Возвращает элемент, только если он единственный и видимый."""
    return locator if locator.count() == 1 and locator.is_visible() else None


def active_reel(page):
    """Находит именно текущий ролик среди остальных элементов ленты."""
    marked = page.locator(ACTIVE)
    if marked.count():
        return unique(marked)
    # Если атрибут is-active отсутствует, ищем ролик по центру видимой области.
    reels = page.locator("ytd-reel-video-renderer:visible")
    centered = reels.evaluate_all("""els => els.flatMap((e,i) => {
        const r = e.getBoundingClientRect();
        return r.height > 100 && r.top < innerHeight*.45 && r.bottom > innerHeight*.55 ? [i] : [];
    })""")
    return reels.nth(centered[0]) if len(centered) == 1 else None


def screen(page):
    """Определяет текущий экран: лента, комментарии или другой."""
    # Не действуем на скрытых вкладках, вне Shorts или во время ввода текста.
    if not is_shorts(page.url) or not page.evaluate(
        "() => document.visibilityState === 'visible' && document.hasFocus() && "
        "!document.activeElement?.matches('input,textarea,[contenteditable=true]')"
    ):
        return "other"
    if active_reel(page) is None:
        return "other"
    panels = page.locator(PANEL)
    return "comments" if panels.count() == 1 else "other" if panels.count() > 1 else "feed"


def find_button(scope, selector, name=None):
    """Ищет кнопку сначала по структуре страницы, затем по подписи."""
    structural = scope.locator(selector)
    if structural.count():
        return unique(structural)
    if name:
        return unique(scope.get_by_role("button", name=name))
    return None


def perform(page, action, delta=0):
    """Перед действием проверяет экран и нажимает только однозначную кнопку."""
    mode = screen(page)
    if mode == "comments":
        panel = page.locator(PANEL)

        # Находим внутри панели самый большой прокручиваемый элемент и двигаем только его.
        if action == "scroll":
            return panel.evaluate(
                """(p, dy) => {
                const candidates = [p, ...p.querySelectorAll('*')].filter(e =>
                    e.clientHeight > 30 && e.scrollHeight > e.clientHeight + 2 &&
                    /auto|scroll/.test(getComputedStyle(e).overflowY));
                const el = candidates.sort((a,b) => b.clientHeight - a.clientHeight)[0];
                if (!el) return false;
                el.scrollBy({top: dy, behavior: 'instant'});
                return true;
            }""",
                delta,
            )
        button = (
            find_button(panel, "#visibility-button button:visible", CLOSE)
            if action == "close_comments"
            else None
        )
    elif mode == "feed":
        active = active_reel(page)
        if active is None:
            return False

        # Для переключения роликов используем встроенные кнопки навигации Shorts.
        if action in ("next", "previous"):
            direction = "down" if action == "next" else "up"
            name = re.compile(
                (
                    r"^(next (video|short)|следующ(ее|ий) (видео|ролик))"
                    if action == "next"
                    else r"^(previous (video|short)|предыдущ(ее|ий) (видео|ролик))"
                ),
                re.I,
            )
            button = find_button(page, f"#navigation-button-{direction} button:visible", name)
        elif action == "like":
            button = find_button(
                active,
                "like-button-view-model button:visible, ytd-like-button-renderer button:visible",
                LIKE,
            )
            # Лайк не должен сниматься повторным жестом.
            if not button or button.get_attribute("aria-pressed") != "false":
                return False
        elif action == "open_comments":
            button = find_button(
                active,
                "#comments-button button:visible, #comments-button[role=button]:visible",
                COMMENTS,
            )
        else:
            return False
    else:
        return False
    if button is None or not button.is_enabled():
        return False
    button.click(timeout=650, no_wait_after=True)
    return True


class YouTube:
    """Управляет отдельным окном Edge в фоновом потоке."""

    def __init__(self):
        # Храним максимум одну ожидающую команду, чтобы не накапливать старые жесты.
        self.commands = Queue(maxsize=1)
        self.closed = Event()
        self.enabled = False

        # Номер сеанса позволяет легко отменять команды, которые ещё не выполнены.
        self.generation = 0
        self.deadline = 0.0
        self.state = ("other", "", 0.0)
        self.status = "Браузер не запущен"
        self.feedback = ""
        self.thread = None

    def start(self):
        """Запускает браузер или заново включает ожидание Shorts на 60 секунд."""
        if sync_playwright is None:
            self.status = "Установите Playwright для YouTube"
            return
        self.generation += 1
        self.enabled, self.deadline = True, monotonic() + 60
        self.state = ("other", "", 0.0)
        self.status = "Запускаем Edge / ожидаем Shorts"
        self.feedback = ""
        if not self.thread or not self.thread.is_alive():
            self.closed.clear()
            self.thread = Thread(target=self.run, daemon=True)
            self.thread.start()

    def pause(self):
        """Прекращает управление, не закрывая окно браузера."""
        self.generation += 1
        self.enabled = False
        self.state = ("other", "", 0.0)
        self.status = "Управление остановлено"

    def cancel_pending(self):
        """Делает ожидающую команду неактуальной."""
        self.generation += 1

    def send(self, result, state):
        """Передаёт свежий жест в очередь фонового потока."""
        mode, url, seen = state
        if not self.enabled or mode == "other" or monotonic() - seen > 0.35:
            return
        if not result.action and not result.speed:
            return
        try:
            self.commands.put_nowait(
                (self.generation, mode, url, monotonic(), result.action or "scroll", result.speed)
            )
        except Full:
            pass

    def close(self):
        """Останавливает фоновый поток и закрывает браузер."""
        self.pause()
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=3)

    def run(self):
        """Открывает Edge с постоянным локальным профилем."""
        try:
            with sync_playwright() as pw:
                # Профиль хранит сессию браузера между запусками; основной профиль пользователя не трогаем.
                context = pw.chromium.launch_persistent_context(
                    str(ROOT / "browser-profile"),
                    channel="msedge",
                    headless=False,
                    no_viewport=True,
                )
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    if not is_shorts(page.url):
                        try:
                            page.goto(
                                "https://www.youtube.com/shorts/",
                                wait_until="domcontentloaded",
                                timeout=15000,
                            )
                        except Error:
                            pass
                    self.deadline = monotonic() + 60
                    self.loop(context)
                finally:
                    context.close()
        except Error as exc:
            self.status = "Ошибка браузера: " + str(exc).splitlines()[0]
        finally:
            self.enabled = False
            self.state = ("other", "", 0.0)

    def loop(self, context):
        """Следит за активным экраном и обрабатывает свежие команды."""
        last_scroll = monotonic()

        # Проверяем состояние примерно каждые 50 мс, пока приложение работает.
        while not self.closed.wait(0.05):
            pages = [p for p in context.pages if not p.is_closed()]
            if not pages:
                return
            if not self.enabled:
                continue
            now = monotonic()
            page, mode = None, "other"
            # Ищем вкладку с открытой и активной лентой Shorts.
            for p in pages:
                if is_shorts(p.url):
                    try:
                        current = screen(p)
                    except Error:
                        continue
                    if current != "other":
                        page, mode = p, current
                        break
            # Передаём снимок состояния в основной поток приложения.
            self.state = (mode, page.url if page else "", now)
            if page:
                self.deadline = 0
                self.status = "YouTube: " + ("комментарии" if mode == "comments" else "лента")
            elif self.deadline:
                remaining = max(0, round(self.deadline - now))
                self.status = f"Откройте Shorts: {remaining} сек."
                if now >= self.deadline:
                    self.pause()
                    self.status = "Время вышло — нажмите «Начать YouTube» ещё раз"
            else:
                self.status = "Пауза — откройте вкладку Shorts"
            # Забираем команду, только если она есть, не блокируя цикл.
            try:
                generation, expected, url, at, action, speed = self.commands.get_nowait()
            except Empty:
                continue
            # Отбрасываем жесты старого сеанса, другой страницы или старше 350 мс.
            if (
                not self.enabled
                or not page
                or generation != self.generation
                or expected != mode
                or url != page.url
                or monotonic() - at > 0.35
            ):
                continue
            # Переводим скорость в пиксели с учётом времени между шагами.
            if action == "scroll":
                delta = round(speed * 850 * min(0.12, max(0.05, now - last_scroll)))
                last_scroll = now
            else:
                delta = 0
            try:
                ok = perform(page, action, delta)
                if action != "scroll":
                    self.feedback = (
                        "Команда выполнена"
                        if ok
                        else "Кнопка недоступна или действие уже выполнено"
                    )
            except Error:
                self.feedback = "Страница изменилась — жест пропущен"
